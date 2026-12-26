"""``@tool`` turns a plain function into an MCP tool that passes the gate.

A tool function gets the services as its first argument ``s`` and otherwise only what the model
may fill in. It is synchronous and knows nothing about MCP, which keeps it easy to test.
"""

from __future__ import annotations

import functools
import inspect
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import anyio.to_thread
import mcp_types
from fastmcp import Context
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token, get_context
from pydantic_core import to_jsonable_python

from .config import PROFILES, Settings
from .guard import GREEN, RED, YELLOW, Approvals, Risk, ask_human, effective_profile
from .hub import Hub
from .journal import Journal
from .semantics import Home

TOOLS: list[ToolSpec] = []


@dataclass
class ToolSpec:
    function: Callable
    toolset: str
    risk: str | Callable[..., Risk]
    profile: str
    mini: bool = False

    @property
    def name(self) -> str:
        return self.function.__name__


class Services:
    """Everything a tool needs: openHAB, the journal, the house rules."""

    def __init__(self, settings: Settings, hub: Hub | None = None):
        self.settings = settings
        self.policy = settings.policy
        self.hub = hub or Hub(settings)
        self.journal = Journal(settings.state_dir)
        self.approvals = Approvals(settings.state_dir)

    def home(self) -> Home:
        return Home(self.hub.items(), self.policy.hidden_items)

    def item(self, name: str) -> dict:
        item = self.hub.item(name)
        if name not in self.home().items:
            raise ToolError(f"There is no item {name!r}.")  # hidden: do not even admit it exists
        return item


def tool(toolset: str, risk=GREEN, profile: str | None = None, mini: bool = False):
    """:param risk: a level, or a function(s, **arguments) -> Risk when it depends on the call."""

    def register(function: Callable) -> Callable:
        least = profile or ("read" if risk == GREEN else "admin")
        TOOLS.append(ToolSpec(function, toolset, risk, least, mini))
        return function

    return register


def selected(settings: Settings) -> list[ToolSpec]:
    """The tools this server offers: allowed by the profile, wanted by the toolset."""
    wanted = settings.toolsets
    return [
        spec
        for spec in TOOLS
        if PROFILES.index(spec.profile) <= PROFILES.index(settings.profile)
        and spec.name not in settings.policy.denied_tools
        and ("*" in wanted or spec.toolset in wanted or "mini" in wanted and spec.mini)
    ]


def assess(spec: ToolSpec, s: Services, arguments: dict) -> Risk:
    if callable(spec.risk):
        return spec.risk(s, **arguments)
    return Risk(spec.risk, "" if spec.risk != RED else "it removes something")


def guarded(spec: ToolSpec, s: Services) -> Callable:
    """The function that is registered with FastMCP."""

    @functools.wraps(spec.function)
    async def call(**arguments: Any):
        ctx: Context = get_context()
        token = get_access_token()
        started = time.monotonic()
        plain = to_jsonable_python(arguments)  # for the approval and the audit log
        entry = {"tool": spec.name, "arguments": plain, "by": token.client_id if token else "local"}
        try:
            allowed = effective_profile(s.settings)
            if PROFILES.index(spec.profile) > PROFILES.index(allowed):
                raise ToolError(f"{spec.name} needs the profile {spec.profile!r}, this token has {allowed!r}.")
            risk = await anyio.to_thread.run_sync(lambda: assess(spec, s, arguments))
            entry["risk"] = risk.level
            if risk.level == RED and s.settings.approval != "off":
                question = await ask_human(ctx, s.approvals, s.settings.approval, spec.name, plain, risk.reason)
                if question is not None:
                    entry["result"] = "asked"
                    return question
                entry["approved"] = True
            result = await anyio.to_thread.run_sync(lambda: spec.function(s, **arguments))
            entry["result"] = "ok"
            return result
        except ToolError as err:
            entry["result"] = f"refused: {err}"[:300]
            raise
        except Exception as err:
            entry["result"] = f"failed: {type(err).__name__}: {err}"[:300]
            raise ToolError(f"{type(err).__name__}: {err}") from err
        finally:
            entry["ms"] = round((time.monotonic() - started) * 1000)
            s.journal.audit(**entry)

    signature = inspect.signature(spec.function, eval_str=True)
    call.__signature__ = signature.replace(parameters=list(signature.parameters.values())[1:],
                                           return_annotation=inspect.Signature.empty)  # fmt: skip
    call.__annotations__ = {name: p.annotation for name, p in list(signature.parameters.items())[1:]}
    del call.__wrapped__
    return call


def annotations(spec: ToolSpec) -> mcp_types.ToolAnnotations:
    """Hints for the client. They inform its user interface; protection is up to the gate."""
    return mcp_types.ToolAnnotations(
        read_only_hint=spec.risk == GREEN,
        destructive_hint=spec.risk == RED or callable(spec.risk),
        open_world_hint=False,
    )


__all__ = ["GREEN", "RED", "TOOLS", "YELLOW", "Risk", "Services", "tool"]

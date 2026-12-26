"""The gate every tool call passes: profile, risk, human approval, audit.

    green   reads only                               -> runs
    yellow  ordinary, reversible                      -> runs
    red     doors, alarms, deleting, risky scripts    -> a human has to agree

The decision is made here, in code. Nothing the model writes can change it.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import mcp_types
from fastmcp import Context
from fastmcp.exceptions import ToolError

from .config import PROFILES, Policy, Settings
from .semantics import semantic

GREEN, YELLOW, RED = "green", "yellow", "red"
APPROVAL_LIFETIME = 600  # seconds


@dataclass
class Risk:
    level: str
    reason: str = ""


def protected(item: dict, policy: Policy) -> str | None:
    """Why an item may not be changed without asking, or None."""
    name = item["name"]
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in policy.protected_items):
        return f"{name} is protected by the house rules"
    if (item.get("metadata") or {}).get("mcp", {}).get("value") == "protected":
        return f"{name} is marked as protected in openHAB"
    parts = set(semantic(item).split("_")) | set(item.get("tags") or [])
    hit = parts & set(policy.protected_tags)
    return f"{name} is a {sorted(hit)[0]}" if hit else None


def protected_targets(names, items: dict[str, dict], policy: Policy) -> list[str]:
    """Reasons for all named items: themselves, the equipment around them and group members."""
    members: dict[str, list[str]] = {}
    for item in items.values():
        for group in item.get("groupNames") or []:
            members.setdefault(group, []).append(item["name"])
    reasons, seen, queue = [], set(), [n for n in names if n in items]
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        item = items[name]
        reason = protected(item, policy)
        parent = ((item.get("metadata") or {}).get("semantics") or {}).get("config", {}).get("isPointOf")
        if not reason and parent in items:
            reason = protected(items[parent], policy)
        if reason:
            reasons.append(reason)
        if item.get("type") == "Group":  # a command to a group reaches every member
            queue += members.get(name, [])
    return sorted(set(reasons))


class Approvals:
    """Pending approvals in a file, so that ``ohmcp approve`` can answer from another terminal."""

    def __init__(self, state_dir: Path):
        self.file = state_dir / "approvals.json"
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict]:
        try:
            entries = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in entries.items() if v["expires"] > time.time()}

    def _save(self, entries: dict[str, dict]) -> None:
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.chmod(0o600)
        temporary.replace(self.file)

    def request(self, key: str, text: str) -> str:
        with self._lock:
            entries = self._load()
            for code, entry in entries.items():
                if entry["key"] == key:
                    return code
            code = secrets.token_hex(2).upper()
            entries[code] = {"key": key, "text": text, "approved": False,
                             "expires": time.time() + APPROVAL_LIFETIME}  # fmt: skip
            self._save(entries)
            return code

    def consume(self, key: str) -> bool:
        """True once for an approved call. The same call needs a new approval the next time."""
        with self._lock:
            entries = self._load()
            for code, entry in entries.items():
                if entry["key"] == key and entry["approved"]:
                    del entries[code]
                    self._save(entries)
                    return True
            return False

    def pending(self) -> dict[str, dict]:
        return {k: v for k, v in self._load().items() if not v["approved"]}

    def approve(self, code: str) -> str | None:
        with self._lock:
            entries = self._load()
            entry = entries.get(code.upper())
            if entry is None:
                return None
            entry["approved"] = True
            self._save(entries)
            return entry["text"]


def call_key(tool: str, arguments: dict) -> str:
    """An approval is valid for exactly this tool with exactly these arguments."""
    text = json.dumps([tool, arguments], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def effective_profile(settings: Settings) -> str:
    """Over HTTP the token may allow less than the server, never more."""
    from fastmcp.server.dependencies import get_access_token

    token = get_access_token()
    if token is None:
        return settings.profile
    granted = [s for s in token.scopes if s in PROFILES] or ["read"]
    return min([settings.profile, *granted], key=PROFILES.index)


async def ask_human(ctx: Context, approvals: Approvals, mode: str, tool: str, arguments: dict, reason: str):
    """Returns None when a human agreed, an InputRequiredResult to ask, or raises."""
    key = call_key(tool, arguments)
    question = f"{tool}: {reason}. Allow this once?\n{json.dumps(arguments, ensure_ascii=False)[:600]}"
    if mode == "ask" and _can_ask(ctx):
        if modern(ctx):
            answer = (ctx.input_responses or {}).get("approval")
            if answer is None:
                return _question(question, key)
            # The state travels through the client, but sealed by the server
            if ctx.request_state != key:
                raise ToolError("The approval belongs to a different call.")
            agreed = answer.action == "accept" and bool((answer.content or {}).get("allow"))
        else:
            answer = await ctx.elicit(question, response_type=bool)
            agreed = answer.action == "accept" and bool(answer.data)
        if not agreed:
            raise ToolError(f"The user did not agree ({reason}). Do not try again unasked.")
        return None
    if approvals.consume(key):
        return None
    code = approvals.request(key, question)
    raise ToolError(
        f"A human has to agree: {reason}. Ask the user to run  ohmcp approve {code}  on the "
        f"computer where this server runs (valid for {APPROVAL_LIFETIME // 60} minutes). "
        "Then call this tool again with the same arguments."
    )


def modern(ctx: Context) -> bool:
    """Protocol 2026-07-28 and later: no server-initiated requests, ask via InputRequiredResult."""
    request = ctx.request_context
    return bool(request) and str(request.protocol_version) >= "2026-07-28"


def _can_ask(ctx: Context) -> bool:
    capabilities = getattr(ctx.session, "client_capabilities", None)
    return bool(capabilities and capabilities.elicitation is not None)


def _question(text: str, key: str) -> mcp_types.InputRequiredResult:
    schema = {"type": "object", "required": ["allow"],
              "properties": {"allow": {"type": "boolean", "title": "Allow"}}}  # fmt: skip
    request = mcp_types.ElicitRequest(params=mcp_types.ElicitRequestFormParams(message=text, requested_schema=schema))
    return mcp_types.InputRequiredResult(input_requests={"approval": request}, request_state=key)

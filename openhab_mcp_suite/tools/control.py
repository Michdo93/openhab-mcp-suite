"""Doing something: commands, announcements."""

from __future__ import annotations

import time
from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from ..checks import base_type, check_command
from ..guard import RED, YELLOW, Risk, protected_targets
from ..hub import ok
from ..registry import Services, tool
from .home import ItemName


class Command(BaseModel):
    item: str = Field(description="Exact item name")
    command: str = Field(description="ON, OFF, 0-100, UP, DOWN, STOP, 21.5 °C, PLAY, ...")


def _command_risk(s: Services, commands: list[Command]) -> Risk:
    reasons = protected_targets([c.item for c in commands], s.hub.items(), s.policy)
    return Risk(RED, "; ".join(reasons[:5])) if reasons else Risk(YELLOW)


@tool("home", risk=_command_risk, profile="control", mini=True)
def send_command(
    s: Services,
    commands: Annotated[list[Command], Field(min_length=1, max_length=50)],
) -> str:
    """Switch, dim, move or set items, one or many at once. All commands are checked before the first is sent.

    The answer shows the state afterwards. An unchanged state means the device did not react (yet).
    """
    problems = []
    for c in commands:
        problem = check_command(s.item(c.item), c.command)
        if problem:
            problems.append(f"{c.item}: {problem}")
    if problems:
        raise ToolError("Nothing was sent. " + "; ".join(problems))
    before = {c.item: s.hub.item(c.item).get("state") for c in commands}
    for c in commands:
        ok(s.hub.Items.sendCommand(c.item, c.command))
    pending = {c.item for c in commands}
    after, deadline = dict(before), time.monotonic() + 2
    while pending and time.monotonic() < deadline:
        time.sleep(0.1)
        for name in list(pending):
            after[name] = s.hub.Items.getItemState(name)
            if after[name] != before[name]:
                pending.discard(name)
    return "\n".join(
        f"{c.item}: sent {c.command}, state {before[c.item]} -> {after[c.item]}"
        + (" (unchanged)" if before[c.item] == after[c.item] else "")
        for c in commands
    )


@tool("test", risk=lambda s, name, state: Risk(YELLOW), profile="admin")
def simulate_state(s: Services, name: ItemName, state: str) -> str:
    """Pretend a sensor reported a value (postUpdate). For testing rules; does not reach any device."""
    item = s.item(name)
    if base_type(item) == "Contact" and state not in ("OPEN", "CLOSED"):
        raise ToolError("A Contact is OPEN or CLOSED.")
    old = s.hub.Items.getItemState(name)
    ok(s.hub.Items.postUpdate(name, state))
    time.sleep(0.3)
    new = s.hub.Items.getItemState(name)
    return f"{name}: {old} -> {new}" + (" (openHAB did not accept the value)" if new == old != state else "")


@tool("home", risk=lambda s, text, volume=None: Risk(YELLOW), profile="control")
def say(
    s: Services,
    text: Annotated[str, Field(max_length=500)],
    volume: Annotated[int | None, Field(ge=0, le=100)] = None,
) -> str:
    """Speak a short text aloud at home through openHAB's default voice and speaker."""
    voice = s.hub.Voice.getDefaultVoice()
    sink = s.hub.Audio.getDefaultSink()
    if not isinstance(voice, dict) or not voice.get("id") or not isinstance(sink, dict) or not sink.get("id"):
        raise ToolError("openHAB has no default voice or audio sink. Set both in Settings > Voice and Audio.")
    ok(s.hub.Voice.sayText(text, voice["id"], sink["id"], *([str(volume)] if volume is not None else [])))
    return f"Said on {sink.get('label', sink['id'])}: {text}"

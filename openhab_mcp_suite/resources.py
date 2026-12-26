"""Resources (things to read) and prompts (ways to start)."""

from __future__ import annotations

import json
from pathlib import Path

import anyio.to_thread
from fastmcp import FastMCP

from .registry import Services
from .tools.home import get_item, home_overview

GUIDES = Path(__file__).parent / "guides"


def register(mcp: FastMCP, s: Services) -> None:
    @mcp.resource("openhab://home", mime_type="text/plain")
    async def home() -> str:
        """The home at a glance, same as home_overview."""
        return await anyio.to_thread.run_sync(home_overview, s)

    @mcp.resource("openhab://item/{name}", mime_type="application/json")
    async def item(name: str) -> str:
        """One item with all its facts."""
        facts = await anyio.to_thread.run_sync(get_item, s, name)
        return json.dumps(facts, ensure_ascii=False)

    @mcp.resource("openhab://guide/{topic}", mime_type="text/markdown")
    def guide(topic: str) -> str:
        """How to write rules (topic: rules) and items with the semantic model (topic: model)."""
        known = {p.stem: p for p in GUIDES.glob("*.md")}
        if topic not in known:
            raise ValueError(f"Known topics: {', '.join(sorted(known))}")
        return known[topic].read_text(encoding="utf-8")

    if s.settings.profile == "admin":
        # Tools reach every model, resources only those clients that offer them
        @mcp.tool(name="read_guide", annotations={"readOnlyHint": True})
        def read_guide(topic: str = "rules") -> str:
            """Short guides with working examples. Read 'rules' before save_rule and 'model' before apply_config."""
            return guide(topic)

        @mcp.prompt
        def new_device(device: str, room: str) -> str:
            """Set up a new device from binding to app."""
            return (
                f"I have a new device: {device}. It is in: {room}.\n"
                "Set it up in openHAB. Go step by step and tell me briefly what you do:\n"
                "1. search_addons for the fitting binding, install it if necessary.\n"
                "2. discover_devices. If it is not found, describe_thing_type and ask me for what is missing.\n"
                "3. add_thing and make sure it is ONLINE.\n"
                "4. equip_thing with a fitting equipment tag in the right room.\n"
                "5. Test one harmless command or reading and show me the result."
            )

        @mcp.prompt
        def new_rule(wish: str) -> str:
            """Turn a wish into a tested rule."""
            return (
                f"I want this automation: {wish}\n"
                "Find the items involved with find_items. If something is ambiguous, ask me one question.\n"
                "Read the guide 'rules'. Write the rule, save it with save_rule, and prove that it works "
                "with run_rule and expect, or simulate_state. Then explain it to me in two sentences "
                "without technical terms."
            )

    @mcp.prompt
    def check_home() -> str:
        """A look around: what is open, broken or about to fail."""
        return (
            "Look at my home with home_overview, battery_report and, if available, diagnose_system. "
            "Tell me in plain words what needs attention, most important first, and what can wait. "
            "Do not change anything."
        )

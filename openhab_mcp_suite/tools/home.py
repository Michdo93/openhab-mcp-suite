"""Looking around: what is there, what is it doing."""

from __future__ import annotations

import time
from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..registry import Services, tool
from ..semantics import line, relation, semantic

ItemName = Annotated[str, Field(description="Exact item name, e.g. from find_items")]


@tool("home", mini=True)
def home_overview(s: Services) -> str:
    """The home at a glance: rooms with their devices, and what needs attention. Call this first."""
    home = s.home()
    lines = [f"{len(home.items)} items, {len(home.locations)} locations, {len(home.equipment)} devices"]

    def show(place: dict, depth: int) -> None:
        label = (place.get("label") or place["name"]).split("[")[0].strip()
        devices = [e for e in home.equipment if relation(e, "hasLocation") == place["name"]]
        names = ", ".join((d.get("label") or d["name"]).split("[")[0].strip() for d in devices[:12])
        more = f" (+{len(devices) - 12})" if len(devices) > 12 else ""
        lines.append(f"{'  ' * depth}- {label} [{place['name']}]" + (f": {names}{more}" if names else ""))
        for child in home.locations:
            if relation(child, "isPartOf") == place["name"]:
                show(child, depth + 1)

    for place in home.locations:
        if relation(place, "isPartOf") not in home.items:
            show(place, 0)
    states = [i for i in home.items.values() if i["type"] != "Group"]
    is_open = [i["name"] for i in states if i.get("state") == "OPEN"]
    on = [
        i["name"]
        for i in states
        if i["type"] in ("Switch", "Dimmer", "Color")
        and "Light" in semantic(i) + str(i.get("tags"))
        and str(i.get("state")) not in ("OFF", "0", "NULL", "UNDEF")
        and not str(i.get("state")).endswith(",0")
    ]
    down = [t["label"] for t in s.hub.Things.getThings(summary=True) or []
            if t["statusInfo"]["status"] == "OFFLINE"]  # fmt: skip
    for title, names in (("Open", is_open), ("Lights on", on), ("Offline Things", down)):
        if names:
            lines.append(f"{title}: {', '.join(names[:15])}" + (f" (+{len(names) - 15})" if len(names) > 15 else ""))
    return "\n".join(lines)


@tool("home", mini=True)
def find_items(
    s: Services,
    query: Annotated[str, Field(description="Words as people say them: 'light kitchen', 'Temperatur Bad'")] = "",
    room: Annotated[str, Field(description="Only this room, floor or garden, by name or label")] = "",
    item_type: Annotated[str, Field(description="Only this type, e.g. Switch, Number:Temperature")] = "",
    limit: Annotated[int, Field(ge=1, le=100)] = 20,
) -> str:
    """Find items by everyday words, room or type. Returns name | type | state | label | place."""
    home = s.home()
    found = list(home.items.values())
    if query:
        found = [item for _, item in home.search(query)]
    if room:
        place = home.find_location(room)
        if place is None:
            known = ", ".join(p["name"] for p in home.locations) or "none, the semantic model is empty"
            raise ToolError(f"No location {room!r}. Known locations: {known}")
        inside = {i["name"] for i in home.in_room(place["name"])}
        found = [i for i in found if i["name"] in inside]
    if item_type:
        found = [i for i in found if i["type"] == item_type or i["type"].split(":")[0] == item_type]
    if not found:
        return "Nothing found. Try fewer or other words, or home_overview."
    rows = [line(i, home) for i in found[:limit]]
    if len(found) > limit:
        rows.append(f"... {len(found) - limit} more; narrow the search or raise limit")
    return "\n".join(rows)


@tool("home", mini=True)
def get_item(s: Services, name: ItemName) -> dict:
    """Everything about one item: state, allowed commands, groups, tags, metadata, place."""
    item, home = s.item(name), s.home()
    state = item.get("stateDescription") or {}
    metadata = {k: v for k, v in (item.get("metadata") or {}).items() if k != "semantics"}
    facts = {
        "name": name,
        "type": item["type"],
        "state": item.get("state"),
        "label": item.get("label"),
        "location": home.location_of(item),
        "semantic": semantic(item) or None,
        "groups": item.get("groupNames"),
        "tags": item.get("tags"),
        "read_only": state.get("readOnly") or None,
        "range": [state.get("minimum"), state.get("maximum")] if state.get("maximum") is not None else None,
        "commands": [o.get("command") for o in (item.get("commandDescription") or {}).get("commandOptions") or []],
        "metadata": metadata,
    }
    if item["type"] == "Group":
        facts["members"] = [i["name"] for i in home.items.values() if name in (i.get("groupNames") or [])]
    return {k: v for k, v in facts.items() if v not in (None, [], {})}


@tool("home")
def recent_events(
    s: Services,
    subject: Annotated[str, Field(description="Part of an item name or Thing UID; empty for everything")] = "",
    minutes: Annotated[int, Field(ge=1, le=1440)] = 15,
) -> str:
    """What changed lately: states, commands, Thing status. Only covers the time this server is running."""
    s.hub.items()  # starts the listener on the first call
    home, since = s.home(), time.time() - minutes * 60
    rows = [
        f"{time.strftime('%H:%M:%S', time.localtime(e['time']))} {e['subject']}: {e['text'][:120]}"
        for e in list(s.hub.events)
        if e["time"] >= since
        and subject.lower() in e["subject"].lower()
        and (e["subject"] in home.items or ":" in e["subject"])
    ]
    if not rows:
        return "No events recorded in this time."
    return "\n".join(([f"... {len(rows) - 60} earlier events"] if len(rows) > 60 else []) + rows[-60:])

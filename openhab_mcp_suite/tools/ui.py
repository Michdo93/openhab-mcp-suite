"""Something to look at: sitemaps for the apps, pages for the Main UI."""

from __future__ import annotations

from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..checks import base_type
from ..guard import YELLOW
from ..hub import ok
from ..registry import Services, tool
from ..semantics import Home, relation, semantic

Slug = Annotated[str, Field(pattern=r"^[A-Za-z_]\w*$", description="Short technical name without spaces")]


def _rooms(home: Home, room: str) -> list[dict]:
    if not room:
        return [p for p in home.locations if home.in_room(p["name"])]
    place = home.find_location(room)
    if place is None:
        raise ToolError(f"No location {room!r}.")
    inside = home.rooms_within(place["name"])
    return [p for p in home.locations if p["name"] in inside]


def _points(home: Home, place: str) -> list[dict]:
    """Points directly in this location, not in rooms below it. Switches first, sensors after."""
    found = [
        i for i in home.items.values()
        if i["type"] != "Group" and home.location_of(i) == place
    ]  # fmt: skip
    return sorted(found, key=lambda i: (bool((i.get("stateDescription") or {}).get("readOnly")), i["name"]))


def _plain(item: dict) -> str:
    return (item.get("label") or item["name"]).split("[")[0].strip()


def _label(home: Home, item: dict) -> str:
    """'Licht' says little on a page with ten of them: put the device in front."""
    parent = home.items.get(relation(item, "isPointOf") or "")
    own = _plain(item)
    if parent and semantic(parent).startswith("Equipment") and _plain(parent).lower() not in own.lower():
        return f"{_plain(parent)}: {own}"
    return own


def _reports(item: dict) -> bool:
    """Tagged as something that is measured or reported, not operated."""
    return bool({"Measurement", "Status", "Alarm"} & {*(item.get("tags") or []), *semantic(item).split("_")})


def _widget(home: Home, item: dict) -> dict:
    kind, limits = base_type(item), item.get("stateDescription") or {}
    label = _label(home, item)
    if limits.get("readOnly") or kind in ("Contact", "DateTime", "Location") or _reports(item):
        return {"type": "Text", "item": item["name"], "label": f"{label} [{limits.get('pattern') or '%s'}]"}
    if kind == "Dimmer":
        return {"type": "Slider", "item": item["name"], "label": f"{label} [%d %%]", "switchSupport": True}
    if kind == "Color":
        return {"type": "Colorpicker", "item": item["name"], "label": label}
    if kind == "Number" and "Setpoint" in semantic(item) + str(item.get("tags")):
        return {"type": "Setpoint", "item": item["name"], "label": f"{label} [%.1f %unit%]",
                "minValue": limits.get("minimum") or 5, "maxValue": limits.get("maximum") or 30,
                "step": limits.get("step") or 0.5}  # fmt: skip
    if kind in ("Switch", "Rollershutter", "Player"):
        return {"type": "Switch" if kind != "Player" else "Default", "item": item["name"], "label": label}
    return {"type": "Default", "item": item["name"], "label": label}


@tool("ui", risk=YELLOW, profile="admin")
def build_sitemap(
    s: Services,
    name: Slug,
    label: str,
    room: Annotated[str, Field(description="Only this room or floor; empty for the whole home")] = "",
) -> str:
    """Build a sitemap from the semantic model: one frame per room with fitting controls. Shown by the openHAB apps.

    For an individual layout write the .sitemap text yourself and use apply_config.
    """
    home = s.home()
    frames = [
        {"type": "Frame", "label": _plain(place), "widgets": [_widget(home, i) for i in points]}
        for place in _rooms(home, room)
        if (points := _points(home, place["name"]))
    ]
    if not frames:
        raise ToolError("No room contains points. Give the items semantic tags and a location first.")
    known = {m["name"] for m in s.hub.Sitemaps.getSitemaps() or []}
    before = s.hub.call("get", f"/sitemaps/{name}/definition") if name in known else None
    wanted = {"name": name, "label": label, "widgets": frames}
    s.hub.call("put", f"/sitemaps/{name}", wanted)
    change = s.journal.record("sitemap", name, before, wanted, "build_sitemap")
    count = sum(len(f["widgets"]) for f in frames)
    return f"Sitemap {name}: {len(frames)} room(s), {count} element(s). {s.settings.url}/basicui/app?sitemap={name} Change {change}."


@tool("ui", risk=YELLOW, profile="admin")
def build_page(
    s: Services,
    name: Slug,
    label: str,
    room: Annotated[str, Field(description="Only this room or floor; empty for the whole home")] = "",
) -> str:
    """Build a page for openHAB's Main UI from the semantic model: one card per room."""
    home = s.home()
    cards = []
    for place in _rooms(home, room):
        points = _points(home, place["name"])
        if not points:
            continue
        rows = []
        for item in points:
            kind = _widget(home, item)["type"]
            component = {"Switch": "oh-toggle-item", "Slider": "oh-slider-item", "Setpoint": "oh-stepper-item",
                         "Colorpicker": "oh-colorpicker-item"}.get(kind, "oh-label-item")  # fmt: skip
            if base_type(item) == "Rollershutter":
                component = "oh-rollershutter-item"
            rows.append(
                {"component": component, "config": {"item": item["name"], "title": _label(home, item)}, "slots": {}}
            )
        card = {"component": "oh-list-card", "config": {"title": _plain(place)}, "slots": {"default": rows}}
        cards.append(card)
    if not cards:
        raise ToolError("No room contains points. Give the items semantic tags and a location first.")
    page = {
        "uid": name, "component": "oh-layout-page", "config": {"label": label, "sidebar": True}, "tags": ["MCP"],
        "slots": {"default": [], "masonry": [{"component": "oh-masonry", "config": {}, "slots": {"default": cards}}]},
    }  # fmt: skip
    before = s.hub.UI.getUIComponent("ui:page", name)
    before = before if isinstance(before, dict) and "component" in before else None
    if before:
        ok(s.hub.UI.updateUIComponent("ui:page", name, page))
    else:
        ok(s.hub.UI.addUIComponent("ui:page", page))
    change = s.journal.record("page", name, before, page, "build_page")
    return f"Page {name} with {len(cards)} card(s): {s.settings.url}/page/{name} Change {change}."

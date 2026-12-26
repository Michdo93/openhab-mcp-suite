"""From the box to the living room: add-ons, discovery, Things, equipment."""

from __future__ import annotations

import re
import time
from typing import Annotated, Any

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..guard import RED, YELLOW
from ..hub import ok
from ..journal import MASK, SECRET, mask
from ..registry import Services, tool

ThingUID = Annotated[str, Field(description="e.g. ntp:ntp:local")]


def _addons(s: Services) -> list[dict]:
    return [a for a in ok(s.hub.Addons.getAddons()) if isinstance(a, dict)]


def _addon(s: Services, uid: str) -> dict:
    for addon in _addons(s):
        if uid in (addon["uid"], addon["id"]) and (":" not in addon["uid"]):
            return addon
    raise ToolError(f"There is no official add-on {uid!r}. Use search_addons.")


def _brief(thing: dict) -> str:
    info = thing.get("statusInfo") or {}
    status = info.get("status", "?")
    if status != "ONLINE" and info.get("statusDetail") not in (None, "NONE"):
        status += f"/{info['statusDetail']}"
    text = f"{thing['UID']} | {status} | {thing.get('label', '')}"
    return text + (f" | {info['description'][:150]}" if info.get("description") else "")


@tool("setup", profile="admin")
def search_addons(
    s: Services,
    query: Annotated[str, Field(description="Brand, protocol or purpose: shelly, zigbee, weather")] = "",
    installed: Annotated[bool, Field(description="Only installed add-ons")] = False,
) -> str:
    """Find official openHAB add-ons (bindings, persistence, automation, voice, UI)."""
    words = query.lower().split()
    rows = []
    for a in _addons(s):
        text = f"{a['uid']} {a.get('label')} {a.get('description')} {a.get('keywords')}".lower()
        if (a.get("installed") or not installed) and all(w in text for w in words):
            rank = 0 if words and words[0] in a["uid"] else 1
            rows.append((rank, f"{a['uid']} | {a.get('label')}" + (" | installed" if a.get("installed") else "")))
    rows.sort()
    if not rows:
        return "No add-on matches. Try the protocol (mqtt, http, knx) instead of the brand."
    return "\n".join(r for _, r in rows[:30]) + (f"\n... {len(rows) - 30} more" if len(rows) > 30 else "")


@tool("setup", risk=YELLOW, profile="admin")
def install_addon(s: Services, addon: Annotated[str, Field(description="UID from search_addons")]) -> str:
    """Install an official add-on and wait until it is ready."""
    found = _addon(s, addon)
    if found.get("installed"):
        return f"{found['uid']} is already installed."
    ok(s.hub.Addons.installAddon(found["uid"]))
    for _ in range(120):
        time.sleep(1)
        if ok(s.hub.Addons.getAddon(found["uid"])).get("installed"):
            change = s.journal.record("addon", found["uid"], None, "installed", "install_addon")
            time.sleep(2)  # its services register a moment later
            return f"{found['label']} is installed. Change {change}."
    raise ToolError(f"{found['uid']} was requested but is not installed after two minutes. See read_log.")


@tool("setup", risk=RED, profile="admin")
def uninstall_addon(s: Services, addon: str) -> str:
    """Remove an add-on. Its Things go offline and rules in its language stop working."""
    found = _addon(s, addon)
    if not found.get("installed"):
        return f"{found['uid']} is not installed."
    ok(s.hub.Addons.uninstallAddon(found["uid"]))
    change = s.journal.record("addon", found["uid"], "installed", None, "uninstall_addon")
    return f"{found['label']} is being removed. Change {change}."


@tool("setup", risk=YELLOW, profile="admin")
def discover_devices(
    s: Services,
    binding: Annotated[str, Field(description="Binding ID to scan with, e.g. hue; empty lists the inbox")] = "",
    seconds: Annotated[int, Field(ge=0, le=60)] = 15,
) -> str:
    """Scan the network for new devices and list the inbox. Take one over with add_thing."""
    if binding:
        able = ok(s.hub.Discovery.getDiscoveryBindings())
        if binding not in able:
            raise ToolError(f"{binding!r} cannot scan. Bindings that can: {', '.join(able) or 'none'}")
        ok(s.hub.Discovery.startBindingScan(binding))
        time.sleep(seconds)
    inbox = s.hub.Inbox.getDiscoveredThings(includeIgnored=False)
    rows = [f"{t['thingUID']} | {t.get('label')} | {t.get('thingTypeUID')}" for t in inbox or [] if "thingUID" in t]
    return "\n".join(rows) or "The inbox is empty."


@tool("setup")
def list_things(
    s: Services,
    query: Annotated[str, Field(description="Part of UID or label")] = "",
    problems_only: bool = False,
) -> str:
    """Things (devices and services) with status."""
    things = ok(s.hub.Things.getThings(summary=True))
    rows = [
        _brief(t)
        for t in things
        if query.lower() in f"{t['UID']} {t.get('label')}".lower()
        and not (problems_only and t["statusInfo"]["status"] == "ONLINE")
    ]
    return "\n".join(rows[:80]) + (f"\n... {len(rows) - 80} more" if len(rows) > 80 else "") or "None."


@tool("setup")
def get_thing(s: Services, uid: ThingUID) -> dict:
    """One Thing with configuration (secrets masked), channels and linked items."""
    thing = ok(s.hub.Things.getThing(uid))
    return {
        "uid": uid,
        "label": thing.get("label"),
        "status": thing["statusInfo"],
        "editable": thing.get("editable"),
        "configuration": _mask_config(s, thing),
        "properties": mask(thing.get("properties")),
        "channels": [
            {"id": c["id"], "item_type": c.get("itemType"), "label": c.get("label"), "items": c.get("linkedItems")}
            for c in thing.get("channels") or []
        ],
    }


def _mask_config(s: Services, thing: dict) -> dict:
    kind = s.hub.ThingTypes.getThingType(thing["thingTypeUID"])
    secret = {p["name"] for p in (kind or {}).get("configParameters", []) if p.get("context") == "password"}
    return {
        k: MASK if v and (k in secret or SECRET.search(k)) else v for k, v in (thing.get("configuration") or {}).items()
    }


@tool("setup")
def describe_thing_type(
    s: Services,
    uid: Annotated[str, Field(description="Thing type like ntp:ntp, or a binding ID to list its types")],
) -> Any:
    """What a Thing type needs (configuration) and offers (channels), or all types of a binding."""
    if ":" not in uid:
        kinds = ok(s.hub.ThingTypes.getThingTypes(bindingID=uid))
        if not kinds:
            raise ToolError(f"No Thing types for {uid!r}. Is the binding installed?")
        return [f"{k['UID']} | {k.get('label')}" + (" | bridge" if k.get("bridge") else "") for k in kinds]
    kind = ok(s.hub.ThingTypes.getThingType(uid))
    return {
        "uid": uid,
        "description": kind.get("description"),
        "needs_bridge": kind.get("supportedBridgeTypeUIDs") or None,
        "configuration": [
            {
                key: value
                for key, value in {
                    "name": p["name"], "type": p.get("type"), "required": p.get("required"),
                    "default": p.get("defaultValue") or p.get("default"),
                    "description": (p.get("description") or p.get("label") or "")[:160],
                    "options": [o.get("value") for o in p.get("options") or []][:20],
                }.items()
                if value not in (None, "", [], False)
            }
            for p in kind.get("configParameters") or []
        ],
        "channels": [f"{c.get('id')} | {c.get('label')} | {c.get('typeUID')}" for c in kind.get("channels") or []],
    }  # fmt: skip


@tool("setup", risk=YELLOW, profile="admin")
def add_thing(
    s: Services,
    uid: Annotated[
        str, Field(description="UID from the inbox, or a new one: binding:type:id or binding:type:bridge:id")
    ],
    label: str,
    configuration: Annotated[dict[str, Any] | None, Field(description="Parameters, see describe_thing_type")] = None,
    bridge: Annotated[str | None, Field(description="UID of the bridge, if the type needs one")] = None,
) -> str:
    """Add a device: approves a discovered one from the inbox or creates a new Thing. Reports its status."""
    existing = s.hub.Things.getThing(uid)
    if isinstance(existing, dict) and "UID" in existing:
        raise ToolError(f"{uid} already exists. Change it with configure_thing.")
    inbox = s.hub.Inbox.getDiscoveredThings()
    if any(t.get("thingUID") == uid for t in inbox or []):
        ok(s.hub.Inbox.approveDiscoveryResult(uid, label))
        if configuration:
            time.sleep(1)
            ok(s.hub.Things.updateThingConfiguration(uid, configuration))
    else:
        parts = uid.split(":")
        if len(parts) < 3 or not re.fullmatch(r"[\w:-]+", uid):
            raise ToolError("A UID looks like binding:type:id, e.g. ntp:ntp:berlin")
        kind = s.hub.ThingTypes.getThingType(":".join(parts[:2]))
        if not isinstance(kind, dict) or "UID" not in kind:
            raise ToolError(f"Unknown Thing type {':'.join(parts[:2])}. Is the binding installed?")
        given = configuration or {}
        missing = [p["name"] for p in kind.get("configParameters") or []
                   if p.get("required") and not (p.get("defaultValue") or p.get("default")) and p["name"] not in given]  # fmt: skip
        if missing:
            raise ToolError(f"Missing configuration: {', '.join(missing)}. See describe_thing_type.")
        thing = {"UID": uid, "ID": parts[-1], "thingTypeUID": ":".join(parts[:2]), "label": label,
                 "configuration": given}  # fmt: skip
        if bridge:
            thing["bridgeUID"] = bridge
        ok(s.hub.Things.createThing(thing))
    change = s.journal.record("thing", uid, None, {"UID": uid}, "add_thing")
    return f"{_wait(s, uid)}. Change {change}."


def _wait(s: Services, uid: str, seconds: int = 15) -> str:
    """Status of a Thing once it has settled."""
    thing: dict = {}
    for _ in range(seconds * 2):
        time.sleep(0.5)
        thing = s.hub.Things.getThing(uid)
        if (thing.get("statusInfo") or {}).get("status") in ("ONLINE", "OFFLINE"):
            break
    return _brief(ok(thing))


@tool("setup", risk=YELLOW, profile="admin")
def configure_thing(
    s: Services,
    uid: ThingUID,
    configuration: Annotated[dict[str, Any], Field(description="Only the parameters to change")],
) -> str:
    """Change configuration parameters of a Thing and report its status afterwards."""
    if MASK in configuration.values():
        raise ToolError("Leave out masked values; they stay as they are.")
    before = ok(s.hub.Things.getThing(uid))
    if not before.get("editable", True):
        raise ToolError(f"{uid} comes from a .things file and can only be changed there.")
    ok(s.hub.Things.updateThingConfiguration(uid, {**(before.get("configuration") or {}), **configuration}))
    change = s.journal.record("thing_config", uid, before.get("configuration"), configuration, "configure_thing")
    return f"{_wait(s, uid)}. Change {change}."


@tool("setup", risk=YELLOW, profile="admin")
def enable_thing(s: Services, uid: ThingUID, enabled: bool) -> str:
    """Switch a Thing off or on. Off and on again restarts a stuck connection."""
    ok(s.hub.Things.setThingStatus(uid, enabled))
    if not enabled:
        return f"{uid} is disabled."
    return _wait(s, uid)


@tool("setup", risk=RED, profile="admin")
def delete_thing(s: Services, uid: ThingUID) -> str:
    """Delete a Thing with its links. The items stay."""
    before = ok(s.hub.Things.getThing(uid))
    if not before.get("editable", True):
        raise ToolError(f"{uid} comes from a .things file and can only be deleted there.")
    links = [link for link in s.hub.Links.getLinks() if link["channelUID"].startswith(uid + ":")]
    ok(s.hub.Things.deleteThing(uid))
    change = s.journal.record("thing", uid, {"thing": before, "links": links}, None, "delete_thing")
    return f"{uid} is deleted. Change {change}."


@tool("setup", risk=YELLOW, profile="admin")
def equip_thing(
    s: Services,
    uid: ThingUID,
    room: Annotated[str, Field(description="Location item name or label, e.g. Wohnzimmer")],
    name: Annotated[
        str, Field(description="Prefix for the new items, e.g. Wohnzimmer_Stehlampe", pattern=r"^[A-Za-z_]\w*$")
    ],
    label: str,
    equipment: Annotated[
        str, Field(description="Semantic equipment tag: Lightbulb, PowerOutlet, Sensor, WebService ...")
    ],
    channels: Annotated[list[str] | None, Field(description="Channel IDs; empty for all that are not advanced")] = None,
) -> str:
    """Make a Thing usable: creates an equipment group in the room, one item per channel, and the links."""
    thing, home = ok(s.hub.Things.getThing(uid)), s.home()
    place = home.find_location(room)
    if place is None:
        raise ToolError(f"No location {room!r}. Create it with apply_config: Group {re.sub(r'[^A-Za-z0-9]', '_', room)} \"{room}\" [\"Room\"]")  # fmt: skip
    known = {t["name"] for t in ok(s.hub.Tags.getTags()) if t["uid"].startswith("Equipment")}
    if equipment not in known:
        import difflib

        close = difflib.get_close_matches(equipment, known, n=5, cutoff=0.4)
        raise ToolError(f"{equipment!r} is no equipment tag. Similar: {', '.join(close) or 'Sensor, Lightbulb'}")
    chosen = [c for c in thing.get("channels") or [] if c.get("kind") == "STATE"]
    if channels:
        unknown = set(channels) - {c["id"] for c in chosen}
        if unknown:
            raise ToolError(f"No such channels: {', '.join(unknown)}. Available: {', '.join(c['id'] for c in chosen)}")
        chosen = [c for c in chosen if c["id"] in channels]
    elif len(chosen) > 25:
        raise ToolError(f"{len(chosen)} channels. Name the ones you need: {', '.join(c['id'] for c in chosen)}")
    new = [{"type": "Group", "name": name, "label": label, "tags": [equipment], "groupNames": [place["name"]]}]
    links = []
    for channel in chosen:
        point = f"{name}_{re.sub(r'[^A-Za-z0-9]+', '_', channel['id']).title().replace('_', '')}"
        tags = channel.get("defaultTags") or ["Point"]
        new.append({"type": channel["itemType"], "name": point, "label": channel.get("label") or channel["id"],
                    "tags": tags, "groupNames": [name]})  # fmt: skip
        links.append((point, channel["uid"]))
    taken = [i["name"] for i in new if i["name"] in home.items]
    if taken:
        raise ToolError(f"These items already exist: {', '.join(taken)}. Choose another name.")
    changes = []
    for item in new:
        ok(s.hub.Items.addOrUpdateItem(item["name"], item))
        changes.append(s.journal.record("item", item["name"], None, item, "equip_thing"))
    for point, channel in links:
        ok(s.hub.Links.linkItemToChannel(point, channel, {}))
        changes.append(s.journal.record("link", f"{point}|{channel}", None, {}, "equip_thing"))
    s.hub.touch()
    time.sleep(1)
    states = "\n".join(f"{p}: {s.hub.Items.getItemState(p)}" for p, _ in links)
    return f"{label} is in {place['name']} with {len(links)} linked items. Changes {changes[0]} to {changes[-1]}.\n{states}"

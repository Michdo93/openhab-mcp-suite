"""Items, links and metadata, written in the languages openHAB users already know."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..checks import parse
from ..guard import RED, YELLOW, Risk, protected, protected_targets
from ..hub import ok
from ..registry import Services, tool
from .home import ItemName

Format = Literal["items", "things", "sitemap", "yaml"]
_COMPARED = ("type", "label", "category", "tags", "groupNames", "groupType", "function")
OWN_NAMESPACE = "mcp"  # marks protected items; only humans may touch it


def _channel_reasons(s: Services, channels) -> list[str]:
    """A second item on the channel of a lock would open the same door."""
    channels = set(channels)
    if not channels:
        return []
    linked = [link["itemName"] for link in s.hub.Links.getLinks() if link["channelUID"] in channels]
    return [f"{r} on the same channel" for r in protected_targets(linked, s.hub.items(), s.policy)]


def _plan(s: Services, kind: str, text: str) -> dict[str, list[tuple[str, str, dict, Any]]]:
    """(name, new|changed|same, wanted, current) per object."""
    parsed = parse(s.hub, kind, text)
    if parsed.get("rules"):
        raise ToolError("Rules are saved with save_rule, which also checks the script.")
    plan: dict[str, list] = {"items": [], "things": [], "sitemaps": []}
    current = s.hub.items()
    for wanted in parsed.get("items") or []:
        name, have = wanted["name"], current.get(wanted["name"])
        if OWN_NAMESPACE in (wanted.get("metadata") or {}):
            raise ToolError(f"The metadata namespace {OWN_NAMESPACE!r} belongs to the house rules.")
        if have is None:
            plan["items"].append((name, "new", wanted, None))
            continue
        same = all(_norm(wanted.get(k)) == _norm(have.get(k)) for k in _COMPARED)
        same = same and not wanted.get("metadata") and not wanted.get("channelLinks")
        plan["items"].append((name, "same" if same else "changed", wanted, have))
    for wanted in parsed.get("things") or []:
        have = s.hub.Things.getThing(wanted["UID"])
        have = have if isinstance(have, dict) and "UID" in have else None
        plan["things"].append((wanted["UID"], "changed" if have else "new", wanted, have))
    known = {m["name"] for m in s.hub.Sitemaps.getSitemaps() or []} if parsed.get("sitemaps") else set()
    for wanted in parsed.get("sitemaps") or []:
        name = wanted["name"]
        have = s.hub.call("get", f"/sitemaps/{name}/definition") if name in known else None
        plan["sitemaps"].append((name, "changed" if have else "new", wanted, have))
    if not any(plan.values()):
        raise ToolError("The text contains nothing.")
    return plan


def _norm(value: Any) -> Any:
    return sorted(value) if isinstance(value, list) else value or None


def _describe(plan: dict) -> str:
    rows = [f"{state}: {key}" for group in plan.values() for key, state, _, _ in group]
    return "\n".join(rows)


def _warnings(s: Services, plan: dict) -> list[str]:
    names = set(s.hub.items()) | {key for key, *_ in plan["items"]}
    notes = []
    for key, _, wanted, have in plan["items"]:
        notes += [f"{key}: group {g} does not exist" for g in wanted.get("groupNames") or [] if g not in names]
        if have and not have.get("editable", True):
            notes.append(f"{key}: comes from an .items file and cannot be changed here")

    def used(widgets):
        for w in widgets or []:
            if w.get("item"):
                yield w["item"]
            yield from used(w.get("widgets"))

    for key, _, wanted, _ in plan["sitemaps"]:
        notes += [f"{key}: item {i} does not exist" for i in sorted(set(used(wanted.get("widgets"))) - names)]
    return notes


@tool("setup", profile="admin")
def check_config(s: Services, format: Format, text: str) -> str:
    """Check configuration in openHAB's file syntax without saving: syntax, missing items and groups, what would change."""
    plan = _plan(s, format, text)
    notes = _warnings(s, plan)
    return _describe(plan) + ("\nProblems:\n" + "\n".join(notes) if notes else "\nNo problems found.")


def _apply_risk(s: Services, format: Format, text: str) -> Risk:
    plan = _plan(s, format, text)
    items = s.hub.items()
    reasons = [r for _, state, _, have in plan["items"] if state == "changed" and (r := protected(have, s.policy))]
    channels = [link["channelUID"] for _, _, w, _ in plan["items"] for link in w.get("channelLinks") or []]
    reasons += _channel_reasons(s, channels)
    # Joining a group makes an item receive its commands, leaving one can disarm an alarm
    changed = [key for key, state, _, _ in plan["items"] if state == "changed"]
    reasons += protected_targets(changed, items, s.policy)
    return Risk(RED, "; ".join(sorted(set(reasons))[:5])) if reasons else Risk(YELLOW)


@tool("setup", risk=_apply_risk, profile="admin")
def apply_config(s: Services, format: Format, text: str) -> str:
    """Create or change items, Things or sitemaps from text in openHAB's file syntax (.items, .things, .sitemap, YAML).

    Checked first; with any problem nothing is saved. Rooms and devices are Groups with semantic tags:
    Group Kueche "Küche" ["Kitchen"]    Dimmer Kueche_Licht "Licht" (Kueche_Lampe) ["Control","Light"]
    """
    plan = _plan(s, format, text)
    notes = _warnings(s, plan)
    if notes:
        raise ToolError("Nothing was saved. " + "; ".join(notes))
    changes = []
    for name, state, wanted, have in plan["items"]:
        if state != "same":
            _save_item(s, wanted)
            changes.append(s.journal.record("item", name, have, wanted, "apply_config"))
        for link in wanted.get("channelLinks") or []:
            ok(s.hub.Links.linkItemToChannel(name, link["channelUID"], link.get("configuration") or {}))
            changes.append(s.journal.record("link", f"{name}|{link['channelUID']}", None, {}, "apply_config"))
    for uid, _, wanted, have in plan["things"]:
        wanted.setdefault("ID", uid.split(":")[-1])
        if have:
            ok(s.hub.Things.updateThing(uid, {**have, **wanted}))
        else:
            ok(s.hub.Things.createThing(wanted))
        changes.append(
            s.journal.record("thing", uid, have and {"thing": have, "links": []}, {"UID": uid}, "apply_config")
        )
    for name, _, wanted, have in plan["sitemaps"]:
        s.hub.call("put", f"/sitemaps/{name}", wanted)
        changes.append(s.journal.record("sitemap", name, have, wanted, "apply_config"))
    s.hub.touch()
    return _describe(plan) + (f"\nSaved. Changes: {', '.join(changes)}" if changes else "\nNothing to do.")


def _save_item(s: Services, wanted: dict) -> None:
    name = wanted["name"]
    body = {k: wanted[k] for k in ("name", *_COMPARED) if wanted.get(k) is not None}
    ok(s.hub.Items.addOrUpdateItem(name, body))
    metadata = dict(wanted.get("metadata") or {})
    if wanted.get("format"):
        entry = metadata.setdefault("stateDescription", {"value": " ", "config": {}})
        entry.setdefault("config", {}).setdefault("pattern", wanted["format"])
    for namespace, entry in metadata.items():
        if namespace != "semantics":
            ok(
                s.hub.Items.addMetadata(
                    name, namespace, {"value": entry.get("value") or " ", "config": entry.get("config") or {}}
                )
            )


@tool("setup", risk=RED, profile="admin")
def delete_item(s: Services, name: ItemName) -> str:
    """Delete an item with its links and metadata. Says first what still uses it."""
    item = s.item(name)
    if not item.get("editable", True):
        raise ToolError(f"{name} comes from an .items file and can only be deleted there.")
    links = [link for link in s.hub.Links.getLinks() if link["itemName"] == name]
    ok(s.hub.Items.deleteItem(name))
    for link in links:
        s.hub.Links.unlinkItemFromChannel(name, link["channelUID"])
    s.hub.touch()
    change = s.journal.record("item", name, {**item, "channelLinks": links}, None, "delete_item")
    return f"{name} is deleted. Change {change}."


def _link_risk(s: Services, item: str, channel: str, profile: dict | None = None, remove: bool = False) -> Risk:
    reasons = protected_targets([item], s.hub.items(), s.policy) + _channel_reasons(s, [channel])
    return Risk(RED, "; ".join(reasons)) if reasons else Risk(YELLOW)


@tool("setup", risk=_link_risk, profile="admin")
def link_item(
    s: Services,
    item: ItemName,
    channel: Annotated[str, Field(description="Channel UID, e.g. ntp:ntp:local:dateTime")],
    profile: Annotated[
        dict[str, Any] | None, Field(description='Link configuration, e.g. {"profile": "system:follow"}')
    ] = None,
    remove: bool = False,
) -> str:
    """Connect an item to a channel of a Thing, or remove the connection."""
    s.item(item)
    before = next((x for x in s.hub.Links.getLinks() if x["itemName"] == item and x["channelUID"] == channel), None)
    if remove:
        if before is None:
            raise ToolError("There is no such link.")
        ok(s.hub.Links.unlinkItemFromChannel(item, channel))
        after = None
    else:
        thing = ok(s.hub.Things.getThing(channel.rsplit(":", 1)[0].split("#")[0]))
        found = next((c for c in thing.get("channels") or [] if c["uid"] == channel), None)
        if found is None:
            raise ToolError(
                f"No channel {channel}. Available: {', '.join(c['uid'] for c in thing.get('channels') or [])[:800]}"
            )
        ok(s.hub.Links.linkItemToChannel(item, channel, profile or {}))
        after = profile or {}
    change = s.journal.record(
        "link", f"{item}|{channel}", before and before.get("configuration", {}), after, "link_item"
    )
    return f"{item} {'is no longer linked' if remove else 'is linked'} to {channel}. Change {change}."


@tool(
    "setup", risk=lambda s, item, namespace, value="", config=None, remove=False: _item_risk(s, item), profile="admin"
)
def set_metadata(
    s: Services,
    item: ItemName,
    namespace: Annotated[str, Field(description="synonyms, stateDescription, expire, autoupdate, widget, ...")],
    value: str = "",
    config: dict[str, Any] | None = None,
    remove: bool = False,
) -> str:
    """Set or remove metadata of an item. 'synonyms' (comma separated) helps find_items understand everyday names."""
    if namespace in ("semantics", OWN_NAMESPACE):
        raise ToolError("semantics follows from the tags; mcp belongs to the house rules.")
    before = (s.item(item).get("metadata") or {}).get(namespace)
    if remove:
        ok(s.hub.Items.removeMetadata(item, namespace))
        after = None
    else:
        after = {"value": value or " ", "config": config or {}}
        ok(s.hub.Items.addMetadata(item, namespace, after))
    s.hub.touch()
    change = s.journal.record("metadata", f"{item}|{namespace}", before, after, "set_metadata")
    return f"Metadata {namespace} of {item} is {'removed' if remove else 'set'}. Change {change}."


def _item_risk(s: Services, item: str) -> Risk:
    reasons = protected_targets([item], s.hub.items(), s.policy)
    return Risk(RED, "; ".join(reasons)) if reasons else Risk(YELLOW)


@tool("setup", profile="admin")
def export_config(
    s: Services,
    kind: Literal["items", "things", "sitemaps", "rules"],
    names: Annotated[list[str] | None, Field(description="Names or UIDs; empty for all")] = None,
) -> str:
    """Show items, Things, sitemaps or rules in openHAB's file syntax, as a backup or as a pattern for new ones."""
    media = {"items": "text/vnd.openhab.dsl.item", "things": "text/vnd.openhab.dsl.thing",
             "sitemaps": "text/vnd.openhab.dsl.sitemap", "rules": "application/yaml"}[kind]  # fmt: skip
    if not names:
        names = {
            "items": lambda: list(s.home().items),
            "things": lambda: [t["UID"] for t in s.hub.Things.getThings(summary=True)],
            "sitemaps": lambda: [m["name"] for m in s.hub.Sitemaps.getSitemaps()],
            "rules": lambda: [r["uid"] for r in s.hub.Rules.getRules(summary=True)],
        }[kind]()
    if kind == "items":
        for name in names:
            s.item(name)
    if not names:
        return "Nothing to export."
    text = s.hub.call("post", f"/file-format/{kind}", list(names), headers={"Accept": media})
    from ..journal import MASK, SECRET

    rows = []
    for row in str(text).splitlines():
        key = row.split("=")[0].split(":")[0]
        rows.append(f"{key.rstrip()} {MASK}" if kind == "things" and SECRET.search(key) else row)
    text = "\n".join(rows)
    return text if len(text) < 20000 else text[:20000] + "\n... cut off; name the objects you need"

"""Taking things back."""

from __future__ import annotations

from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..guard import RED, YELLOW, Risk, protected_targets
from ..hub import ok
from ..registry import Services, tool
from .config import _save_item


@tool("changes", profile="admin")
def list_changes(s: Services, limit: Annotated[int, Field(ge=1, le=200)] = 20) -> str:
    """What this server has changed in the configuration, newest last. Each entry can be undone."""
    rows = []
    for c in s.journal.changes()[-limit:]:
        what = "created" if c["before"] is None else "deleted" if c["after"] is None else "changed"
        rows.append(
            f"{c['id']} | {c['time']} | {what} {c['kind']} {c['key']}" + (" | undone" if c["is_undone"] else "")
        )
    return "\n".join(rows) or "No changes yet."


def _changes(s: Services, change: str) -> list[dict]:
    """One change or a range like c3-c7, newest first."""
    known = s.journal.changes()
    first, _, last = change.partition("-")
    ids = [c["id"] for c in known]
    if first not in ids or (last and last not in ids):
        raise ToolError(f"There is no change {change!r}. See list_changes.")
    a, b = ids.index(first), ids.index(last or first)
    return [c for c in reversed(known[a : b + 1]) if not c["is_undone"]]


def _undo_risk(s: Services, change: str) -> Risk:
    names = [c["key"].split("|")[0] for c in _changes(s, change) if c["kind"] in ("item", "link", "metadata")]
    reasons = protected_targets(names, s.hub.items(), s.policy)
    return Risk(RED, "; ".join(reasons)) if reasons else Risk(YELLOW)


@tool("changes", risk=_undo_risk, profile="admin")
def undo_change(
    s: Services,
    change: Annotated[str, Field(description="ID like c7, or a range like c3-c7", pattern=r"^c\d+(-c\d+)?$")],
) -> str:
    """Take back a change of the configuration: restores what was there before."""
    todo = _changes(s, change)
    if not todo:
        return "Already undone."
    rows = []
    for c in todo:
        _restore(s, c["kind"], c["key"], c["before"])
        s.journal.mark_undone(c["id"])
        rows.append(f"{c['id']}: {c['kind']} {c['key']} is as before")
    s.hub.touch()
    return "\n".join(rows)


def _restore(s: Services, kind: str, key: str, before) -> None:
    hub = s.hub
    if kind == "item":
        if before is None:
            ok(hub.Items.deleteItem(key))
            return
        _save_item(s, before)
        for link in before.get("channelLinks") or []:
            ok(hub.Links.linkItemToChannel(key, link["channelUID"], link.get("configuration") or {}))
    elif kind == "link":
        item, channel = key.split("|", 1)
        if before is None:
            hub.Links.unlinkItemFromChannel(item, channel)  # gone already if the item was removed
        else:
            ok(hub.Links.linkItemToChannel(item, channel, before))
    elif kind == "metadata":
        item, namespace = key.split("|", 1)
        ok(
            hub.Items.removeMetadata(item, namespace)
            if before is None
            else hub.Items.addMetadata(item, namespace, before)
        )
    elif kind == "thing":
        if before is None:
            ok(hub.Things.deleteThing(key))
            return
        exists = "UID" in (hub.Things.getThing(key) or {})
        ok(hub.Things.updateThing(key, before["thing"]) if exists else hub.Things.createThing(before["thing"]))
        for link in before["links"]:
            ok(hub.Links.linkItemToChannel(link["itemName"], link["channelUID"], link.get("configuration") or {}))
    elif kind == "thing_config":
        ok(hub.Things.updateThingConfiguration(key, before or {}))
    elif kind == "rule":
        if before is None:
            ok(hub.Rules.deleteRule(key))
        elif "uid" in (hub.Rules.getRule(key) or {}):
            ok(hub.Rules.updateRule(key, before))
        else:
            ok(hub.Rules.createRule(before))
    elif kind == "rule_state":
        ok(hub.Rules.setRuleState(key, before))
    elif kind == "sitemap":
        if before is None:
            hub.call("delete", f"/sitemaps/{key}")
        else:
            hub.call("put", f"/sitemaps/{key}", before)
    elif kind == "page":
        if before is None:
            ok(hub.UI.deleteUIComponent("ui:page", key))
        else:
            ok(hub.UI.updateUIComponent("ui:page", key, before))
    elif kind == "addon":
        ok(hub.Addons.uninstallAddon(key) if before is None else hub.Addons.installAddon(key))
    else:
        raise ToolError(f"Changes of kind {kind!r} cannot be undone.")

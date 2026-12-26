"""Finding out why something does not work."""

from __future__ import annotations

import time
from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from openhab_wtf import RuleGraph, collect, confirm, run_checks
from pydantic import Field

from ..guard import YELLOW
from ..hub import ok
from ..logs import read_logs
from ..registry import Services, tool
from ..semantics import semantic
from .home import ItemName


@tool("diagnose")
def diagnose_system(
    s: Services,
    areas: Annotated[
        list[Literal["system", "things", "links", "items", "rules", "ui", "persistence"]] | None,
        Field(description="Empty for everything"),
    ] = None,
    include_infos: bool = False,
) -> str:
    """Full check-up: offline Things, broken links, dead rules, endless rule loops. With cause, consequence and fix."""
    snap = collect(s.hub.client)
    findings, _, _ = confirm(s.hub.client, run_checks(snap, areas))
    rows = [f"openHAB {snap.version}: {len(snap.things)} Things, {len(snap.items)} items, {len(snap.rules)} rules"]
    shown = [f for f in findings if include_infos or f.severity != "info"]
    for f in shown[:40]:
        rows.append(f"[{f.severity}] {f.message}")
        rows += [f"  {d}" for d in f.details[:3]] + [f"  -> {c}" for c in f.consequences[:3]]
        if f.fix:
            rows.append(f"  fix: {f.fix}")
    if not shown:
        rows.append("Nothing found that is broken.")
    if len(shown) > 40:
        rows.append(f"... {len(shown) - 40} more findings; choose an area")
    return "\n".join(rows)


@tool("diagnose")
def explain_item(s: Services, name: ItemName) -> str:
    """Why is this item the way it is? Source, Thing status, rules that write or read it, latest events."""
    item = s.item(name)
    snap = collect(s.hub.client)
    rows = [f"{name} ({item['type']}) is {item.get('state')}"]
    links = snap.links_by_item.get(name) or []
    for link in links:
        thing = snap.thing_of_channel.get(link["channel"])
        if thing is None:
            rows.append(f"linked to {link['channel']}, but this channel does not exist")
        else:
            rows.append(f"linked to {link['channel']}, Thing {thing['label']} is {thing['status']}"
                        + (f" ({thing.get('description')})" if thing.get("description") else ""))  # fmt: skip
    if not links:
        rows.append("not linked to a channel: only rules, persistence or people change it")
    if item.get("groupNames"):
        rows.append(f"member of {', '.join(item['groupNames'])}; commands to these groups reach it")
    graph = RuleGraph(snap)
    for rule in snap.rules:
        info = graph.info[rule["uid"]]
        state = " (disabled)" if rule.get("detail") == "DISABLED" else ""
        writes = sorted({f"{w.kind} {w.value or '?'}" for w in info.writes if w.item == name})
        if writes:
            rows.append(f"rule {rule['name']!r} [{rule['uid']}]{state} writes it: {', '.join(writes)}")
        if any(name in map(str, (t.get("config") or {}).values()) for t in rule.get("triggers") or []):
            rows.append(f"rule {rule['name']!r} [{rule['uid']}]{state} is triggered by it")
        elif not writes and name in info.referenced:
            rows.append(f"rule {rule['name']!r} [{rule['uid']}]{state} reads it")
    recent = [e for e in s.hub.events if e["subject"] == name][-5:]
    rows += [f"{time.strftime('%H:%M:%S', time.localtime(e['time']))} {e['text'][:120]}" for e in recent]
    return "\n".join(rows)


@tool("diagnose")
def audit_model(s: Services) -> str:
    """Tidy-up list: items without room or meaning, empty groups, problems openHAB itself reports in the semantic model."""
    home = s.home()
    points = [i for i in home.items.values() if i["type"] != "Group"]
    linked = {link["itemName"] for link in s.hub.Links.getLinks() or []}
    groups = {g for i in home.items.values() for g in i.get("groupNames") or []}
    lists = {
        "Without meaning (no semantic tag)": [i["name"] for i in points if not semantic(i)],
        "Without a room": [i["name"] for i in points if semantic(i) and not home.location_of(i)],
        "Devices without a room": [e["name"] for e in home.equipment if not home.location_of(e)],
        "Empty groups": [i["name"] for i in home.items.values() if i["type"] == "Group" and i["name"] not in groups],
        "Neither linked nor in a group": [
            i["name"] for i in points if i["name"] not in linked and not i.get("groupNames")
        ],
    }
    rows = [f"{title} ({len(names)}): {', '.join(names[:25])}" + (" ..." if len(names) > 25 else "")
            for title, names in lists.items() if names]  # fmt: skip
    try:
        rows += [f"openHAB: {p['item']}: {p['reason']}" for p in s.hub.call("get", "/items/semantics/health")][:20]
    except ToolError:
        pass  # openHAB before 5.1 has no such endpoint
    return "\n".join(rows) or "The model is tidy."


@tool("diagnose", profile="admin")
def read_log(
    s: Services,
    level: Literal["ERROR", "WARN", "INFO"] = "WARN",
    search: Annotated[str, Field(description="Part of logger or message")] = "",
    minutes: Annotated[int, Field(ge=1, le=10080)] = 60,
    limit: Annotated[int, Field(ge=1, le=200)] = 40,
) -> str:
    """openHAB's log, newest last. level is the minimum: WARN shows warnings and errors."""
    wanted = {"ERROR": ("ERROR",), "WARN": ("ERROR", "WARN"), "INFO": ("ERROR", "WARN", "INFO")}[level]
    rows = [
        f"{e['time']} {e['level']} {e['logger'].split('.')[-1]}: {e['message'][:400]}"
        for e in read_logs(s.hub, since=time.time() - minutes * 60)
        if e["level"] in wanted and search.lower() in f"{e['logger']} {e['message']}".lower()
    ]
    return "\n".join(rows[-limit:]) or "No such entries."


@tool("diagnose", risk=YELLOW, profile="admin")
def set_log_level(
    s: Services,
    logger: Annotated[str, Field(description="e.g. org.openhab.binding.mqtt", pattern=r"^[\w.]+$")],
    level: Literal["DEFAULT", "TRACE", "DEBUG", "INFO", "WARN", "ERROR"],
) -> str:
    """Make a binding log more (DEBUG) while searching for a fault. Set DEFAULT again afterwards."""
    ok(s.hub.Logging.modifyOrAddLogger(logger, level))
    return f"{logger} logs at {level}."

"""Rules in Rules DSL, JavaScript and Python: written, checked, tried out, taken back."""

from __future__ import annotations

import re
import time
from typing import Annotated, Any, Literal

from fastmcp.exceptions import ToolError
from openhab_test_suite import RuleTester
from pydantic import BaseModel, Field

from ..checks import LANGUAGES, check_script, script_facts, triggers_from
from ..guard import RED, YELLOW, Risk, protected_targets
from ..hub import ok
from ..logs import read_logs
from ..registry import Services, tool

Language = Literal["dsl", "javascript", "python"]
_BY_MIME = {mime: name for name, mime in LANGUAGES.items()}
RuleUID = Annotated[str, Field(description="UID from list_rules")]


def _script_risk(s: Services, language: str, script: str, seen: frozenset = frozenset()) -> list[str]:
    facts = script_facts(s.hub, language, script)
    # Every item name in the script counts, not only recognised writes: a hidden write must not slip through
    items = s.hub.items()
    named = {word for word in re.findall(r"\w+", script) if word in items}
    reasons = protected_targets(sorted(named | set(facts["writes"])), items, s.policy)
    if facts["risky"]:
        reasons.append(f"the script uses {', '.join(facts['risky'])}")
    if facts["dynamic"]:
        reasons.append("the script writes to items whose names are computed at runtime")
    for uid in facts["runs_rules"]:
        reasons += _rule_reasons(s, uid, seen)
    return reasons


def _rule_reasons(s: Services, uid: str, seen: frozenset = frozenset()) -> list[str]:
    """What an existing rule could do that needs a human's consent."""
    if uid in seen:
        return []
    seen = seen | {uid}
    rule = s.hub.Rules.getRule(uid)
    reasons: list[str] = []
    if not isinstance(rule, dict) or "actions" not in rule:
        return reasons
    for action in rule["actions"]:
        config = action.get("configuration") or {}
        if "script" in config:
            language = _BY_MIME.get(str(config.get("type", "")).split(";")[0])
            if language is None:
                reasons.append(f"its script language {config.get('type')} is not analysed")
            else:
                reasons += _script_risk(s, language, config["script"], seen)
        elif config.get("itemName"):
            reasons += protected_targets([config["itemName"]], s.hub.items(), s.policy)
        elif action.get("type") == "core.RunRuleAction":
            for other in config.get("ruleUIDs") or []:
                reasons += _rule_reasons(s, other, seen)
        else:
            reasons.append(f"its action {action.get('type')} is not analysed")
    return sorted(set(reasons))


def _risk(reasons: list[str]) -> Risk:
    return Risk(RED, "; ".join(reasons[:5])) if reasons else Risk(YELLOW)


@tool("rules")
def list_rules(s: Services, query: Annotated[str, Field(description="Part of name, UID or tag")] = "") -> str:
    """All rules with status and tags. Scripts and scenes are rules without triggers."""
    rules = ok(s.hub.Rules.getRules(summary=True))
    rows = [
        f"{r['uid']} | {r.get('name')} | {r['status']['status']}"
        + (f"/{r['status']['statusDetail']}" if r["status"].get("statusDetail") not in (None, "NONE") else "")
        + (f" | {', '.join(r['tags'])}" if r.get("tags") else "")
        for r in rules
        if query.lower() in f"{r['uid']} {r.get('name')} {' '.join(r.get('tags') or [])}".lower()
    ]
    return "\n".join(sorted(rows)[:100]) or "No rules."


@tool("rules")
def get_rule(s: Services, uid: RuleUID) -> dict:
    """One rule: triggers, conditions, actions with source code, and the items it writes."""
    rule = ok(s.hub.Rules.getRule(uid))
    keep = ("uid", "name", "description", "tags", "status", "editable", "triggers", "conditions", "actions")
    result: dict[str, Any] = {k: rule[k] for k in keep if rule.get(k) not in (None, [], "")}
    writes = set()
    for action in rule.get("actions") or []:
        config = action.get("configuration") or {}
        language = _BY_MIME.get(str(config.get("type", "")).split(";")[0])
        if language and "script" in config:
            writes |= set(script_facts(s.hub, language, config["script"])["writes"])
        elif config.get("itemName"):
            writes.add(config["itemName"])
    result["writes_items"] = sorted(writes)
    return result


@tool("rules", profile="admin")
def check_rule(
    s: Services,
    language: Language,
    script: str,
    triggers: Annotated[list[str] | None, Field(description="See save_rule")] = None,
) -> str:
    """Check a rule without saving: openHAB compiles the script, all item names are looked up."""
    problems = []
    try:
        triggers_from(s.hub, triggers or [])
    except ToolError as err:
        problems.append(f"triggers: {err}")
    problems += check_script(s.hub, language, script)
    return "Problems:\n" + "\n".join(problems) if problems else "The script compiles and all items exist."


def _save_risk(s: Services, name, language, script, triggers, description="", uid=None) -> Risk:
    reasons = _script_risk(s, language, script) + (_rule_reasons(s, uid) if uid else [])
    if s.policy.approve_every_rule:
        reasons.append("the house rules ask for consent to every rule")
    return _risk(reasons)


@tool("rules", risk=_save_risk, profile="admin")
def save_rule(
    s: Services,
    name: str,
    language: Language,
    script: Annotated[str, Field(description="Only the body, without rule/when/then/end or triggers")],
    triggers: Annotated[
        list[str],
        Field(
            description=(
                "Rules DSL trigger lines: 'Item X changed to ON', 'Member of gX received update', "
                "'Time is 07:30', 'Time cron \"0 0 7 * * ?\"', 'Thing \"uid\" changed to OFFLINE', "
                "'Channel \"astro:sun:local:set#event\" triggered START'. Empty for a script run by hand."
            )
        ),
    ],
    description: str = "",
    uid: Annotated[str | None, Field(description="UID of the rule to replace; empty for a new one")] = None,
) -> str:
    """Save a rule. It is checked first (openHAB compiles it, items must exist) and only then stored and active.

    javascript: items.Flur_Licht.sendCommand('ON'), event.newState
    python:     from openhab import Registry; Registry.getItem("Flur_Licht").sendCommand("ON")
    dsl:        Flur_Licht.sendCommand(ON)
    Afterwards try it with run_rule.
    """
    modules = triggers_from(s.hub, triggers)
    problems = check_script(s.hub, language, script)
    if problems:
        raise ToolError("Not saved. " + "\n".join(problems))
    before = None
    if uid:
        before = ok(s.hub.Rules.getRule(uid))
        if not before.get("editable", True):
            raise ToolError(f"{uid} comes from a file and can only be changed there.")
    uid = uid or "mcp_" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] + f"_{int(time.time()) % 100000}"
    rule = {
        "uid": uid, "name": name, "description": description,
        "tags": sorted({*(before or {}).get("tags", []), "MCP", *(["Script"] if not modules else [])}),
        "triggers": modules, "conditions": (before or {}).get("conditions") or [],
        "actions": [{"id": "script", "type": "script.ScriptAction",
                     "configuration": {"type": LANGUAGES[language], "script": script}}],
    }  # fmt: skip
    if before:
        ok(s.hub.Rules.updateRule(uid, rule))
    else:
        ok(s.hub.Rules.createRule(rule))
    change = s.journal.record("rule", uid, before, rule, "save_rule")
    status = ok(s.hub.Rules.getRule(uid))["status"]
    if status["status"] == "UNINITIALIZED":
        return f"{uid} is saved, but openHAB cannot start it: {status}. Change {change}."
    return f"{uid} is saved and active ({status['status']}). Change {change}. Try it with run_rule."


class Expectation(BaseModel):
    item: str
    state: str = Field(description="State the item should have after the run")


@tool("rules", risk=lambda s, uid, expect=None, timeout=10: _risk(_rule_reasons(s, uid)), profile="control")
def run_rule(
    s: Services,
    uid: RuleUID,
    expect: Annotated[list[Expectation] | None, Field(description="States that prove the rule works")] = None,
    timeout: Annotated[int, Field(ge=1, le=60)] = 10,
) -> str:
    """Run a rule now. Reports errors from openHAB's log and whether the expected states came true."""
    tester = RuleTester(s.hub.client)
    if tester.isRuleDisabled(uid):
        raise ToolError(f"{uid} is disabled.")
    for e in expect or []:
        s.item(e.item)
    started = time.time()
    ok(s.hub.Rules.runNow(uid))
    deadline = time.monotonic() + timeout
    open_ = list(expect or [])
    time.sleep(0.3)
    while time.monotonic() < deadline:
        open_ = [e for e in open_ if not _same(s.hub.Items.getItemState(e.item), e.state)]
        if not open_ and not tester.isRuleRunning(uid):
            break
        time.sleep(0.2)
    rows = [f"{uid} ran."]
    for e in expect or []:
        rows.append(f"{'missed' if e in open_ else 'as expected'}: {e.item} is {s.hub.Items.getItemState(e.item)}"
                    + (f", expected {e.state}" if e in open_ else ""))  # fmt: skip
    try:
        errors = [r for r in read_logs(s.hub, since=started - 0.5) if r["level"] == "ERROR" and uid in r["message"]]
        rows += [f"ERROR in the log: {r['message'][:500]}" for r in errors[-3:]]
    except ToolError as err:
        rows.append(f"The log could not be read: {err}")
    return "\n".join(rows)


def _same(state: Any, wanted: str) -> bool:
    try:
        return abs(float(str(state).split()[0]) - float(wanted.split()[0])) < 1e-6
    except (ValueError, IndexError):
        return str(state) == wanted


@tool("rules", risk=lambda s, uid, enabled: _risk(_rule_reasons(s, uid) if enabled else []), profile="admin")
def enable_rule(s: Services, uid: RuleUID, enabled: bool) -> str:
    """Switch a rule on or off without deleting it."""
    before = ok(s.hub.Rules.getRule(uid))["status"].get("statusDetail") != "DISABLED"
    ok(s.hub.Rules.setRuleState(uid, enabled))
    change = s.journal.record("rule_state", uid, before, enabled, "enable_rule")
    return f"{uid} is {'active' if enabled else 'disabled'}. Change {change}."


@tool("rules", risk=RED, profile="admin")
def delete_rule(s: Services, uid: RuleUID) -> str:
    """Delete a rule. enable_rule(false) is often the better choice."""
    before = ok(s.hub.Rules.getRule(uid))
    if not before.get("editable", True):
        raise ToolError(f"{uid} comes from a file and can only be deleted there.")
    ok(s.hub.Rules.deleteRule(uid))
    change = s.journal.record("rule", uid, before, None, "delete_rule")
    return f"{uid} is deleted. Change {change}."

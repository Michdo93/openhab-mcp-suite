"""Checks before anything is written: commands, configuration text and rule scripts.

Two sources of truth are used on purpose. The value ranges come from the validators of
openhab-test-suite, the syntax is judged by openHAB itself (its own parsers and script engines).
"""

from __future__ import annotations

import json
import re
import secrets
import time

import requests
from fastmcp.exceptions import ToolError
from openhab_test_suite import ItemTester
from openhab_wtf.scripts import analyse

from .hub import Hub, ok

LANGUAGES = {
    "dsl": "application/vnd.openhab.dsl.rule",
    "javascript": "application/javascript",
    "python": "application/x-python3",
}
ENGINES = {"javascript": "automation-jsscripting", "python": "automation-pythonscripting"}
FORMATS = {
    "items": "text/vnd.openhab.dsl.item",
    "things": "text/vnd.openhab.dsl.thing",
    "sitemap": "text/vnd.openhab.dsl.sitemap",
    "rules": "application/vnd.openhab.dsl.rule",
    "yaml": "application/yaml",
}
RISKY = (
    "exec", "http", "java.type", "require('fs", 'require("fs', "subprocess", "import os", "__import__",
    "eval(", "java.io", "java.nio", "runtime.getruntime", "scriptexecution", "socket", "open(",
)  # fmt: skip


def base_type(item: dict) -> str:
    kind = item.get("type", "")
    if kind == "Group":
        kind = item.get("groupType") or "Group"
    return kind.split(":")[0]


def check_command(item: dict, command: str) -> str | None:
    """None if openHAB will understand the command, otherwise what is wrong with it."""
    kind = base_type(item)
    if kind == "Contact":
        return "a Contact reports a state and cannot be commanded"
    if (item.get("stateDescription") or {}).get("readOnly"):
        return "the item is read-only (a sensor)"
    if command.strip().upper() == "REFRESH":
        return None
    options = [o.get("command") for o in (item.get("commandDescription") or {}).get("commandOptions") or []]
    if options and kind == "String" and command not in options:
        return f"allowed commands: {', '.join(map(str, options))}"
    validator = getattr(ItemTester, f"_isValid{kind}Value", None)
    if validator and not validator(command):
        allowed = {
            "Switch": "ON, OFF",
            "Dimmer": "ON, OFF, INCREASE, DECREASE, 0-100",
            "Rollershutter": "UP, DOWN, STOP, MOVE, 0-100",
            "Color": "ON, OFF, INCREASE, DECREASE, 0-100 or hue,saturation,brightness",
            "Player": "PLAY, PAUSE, NEXT, PREVIOUS, REWIND, FASTFORWARD",
            "Number": "a number, optionally with a unit",
        }.get(kind, "see the item type")
        return f"{command!r} does not fit a {kind} item ({allowed})"
    limits = item.get("stateDescription") or {}
    try:
        number = float(command.split()[0])
    except (ValueError, IndexError):
        return None
    low, high = limits.get("minimum"), limits.get("maximum")
    if low is not None and number < low or high is not None and number > high:
        return f"{command} is outside {low} to {high}"
    return None


def parse(hub: Hub, kind: str, text: str) -> dict:
    """Lets openHAB parse configuration text without storing it. Raises with line and column."""
    if kind not in FORMATS:
        raise ToolError(f"format must be one of {', '.join(FORMATS)}")
    try:
        return hub.client.post(
            "/file-format/parse",
            headers={"Content-Type": FORMATS[kind], "Accept": "application/json"},
            data=text,
        )
    except requests.exceptions.HTTPError as err:
        reason = str(err)
        reason = reason[reason.find(" (") + 2 : -1] if " (" in reason else reason
        raise ToolError(f"openHAB rejects this {kind} text: {reason}") from err


def triggers_from(hub: Hub, triggers: list[str]) -> list[dict]:
    """Rules DSL trigger lines -> trigger modules, translated by openHAB's own parser."""
    if not triggers:
        return []
    lines = " or\n    ".join(t.strip() for t in triggers)
    parsed = parse(hub, "rules", f'rule "check"\nwhen\n    {lines}\nthen\n    logInfo("x", "x")\nend\n')
    return parsed["rules"][0]["triggers"]


def script_facts(hub: Hub, language: str, script: str) -> dict:
    """What a script touches, as far as that can be read from its source."""
    items = hub.items()
    info = analyse(script, LANGUAGES[language], items)
    return {
        "writes": sorted({w.item for w in info.writes}),
        "missing": sorted((info.referenced | {w.item for w in info.writes}) - set(items)),
        "unknown_names": sorted(info.unresolved),
        "runs_rules": sorted(info.runs),
        "dynamic": info.dynamic,
        "risky": sorted({r.strip("(") for r in RISKY if r in script.lower()}),
    }


def check_script(hub: Hub, language: str, script: str) -> list[str]:
    """Problems of a rule script; an empty list means: compiles, and all named items exist."""
    if language not in LANGUAGES:
        raise ToolError(f"language must be one of {', '.join(LANGUAGES)}")
    problems = []
    if language == "dsl":
        try:
            parse(hub, "rules", f'rule "check"\nwhen\n    System started\nthen\n{script}\nend\n')
        except ToolError as err:
            # Four lines of the wrapper come before the script
            problems.append(re.sub(r"\[(\d+),(\d+)\]", lambda m: f"line {int(m[1]) - 4}, column {m[2]}", str(err)))
    else:
        problem = _probe(hub, language, script)
        if problem:
            problems.append(problem)
    facts = script_facts(hub, language, script)
    problems += [f"there is no item {name!r}" for name in facts["missing"]]
    problems += [f"{name!r} is neither an item nor a local variable" for name in facts["unknown_names"]]
    return problems


# The script is handed to the engine as a string and compiled, never executed.
_PROBES = {
    "javascript": (
        "var r; try {{ new Function({source}); r = 'OK'; }} catch (e) {{ r = 'ERR ' + e; }}\n"
        "items.getItem('{item}').postUpdate('{nonce} ' + r);"
    ),
    "python": (
        "from openhab import Registry\n"
        "try:\n    compile({source}, 'rule', 'exec')\n    r = 'OK'\n"
        "except SyntaxError as e:\n    r = 'ERR line ' + str(e.lineno) + ': ' + str(e.msg)\n"
        "Registry.getItem('{item}').postUpdate('{nonce} ' + r)"
    ),
}


def _probe(hub: Hub, language: str, script: str, timeout: float = 30) -> str | None:
    """Compiles the script in openHAB's own engine via a temporary rule and a temporary item."""
    types = {o.get("value") for m in _script_types(hub) for o in m}
    if LANGUAGES[language] not in types:
        return f"openHAB cannot run {language} yet: install_addon('{ENGINES[language]}') first"
    nonce = secrets.token_hex(4)
    uid = item = f"ohmcp_probe_{nonce}"
    body = _PROBES[language].format(source=json.dumps(script), item=item, nonce=nonce)
    ok(hub.Items.addOrUpdateItem(item, {"type": "String", "name": item, "label": "MCP syntax check"}))
    try:
        action = {"id": "1", "type": "script.ScriptAction",
                  "configuration": {"type": LANGUAGES[language], "script": body}}  # fmt: skip
        ok(hub.Rules.createRule({"uid": uid, "name": uid, "triggers": [], "conditions": [],
                                 "actions": [action], "tags": ["Script"]}))  # fmt: skip
        ok(hub.Rules.runNow(uid))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = str(hub.Items.getItemState(item))
            if state.startswith(nonce):
                answer = state[len(nonce) + 1 :].strip()
                return None if answer == "OK" else answer.removeprefix("ERR ").strip()
            time.sleep(0.2)
        return f"the {language} engine did not answer within {timeout:.0f} s"
    finally:
        hub.Rules.deleteRule(uid)
        hub.Items.deleteItem(item)


def _script_types(hub: Hub):
    module = ok(hub.ModuleTypes.getModuleType("script.ScriptAction"))
    for parameter in module.get("configDescriptions") or []:
        if parameter.get("name") == "type":
            yield parameter.get("options") or []

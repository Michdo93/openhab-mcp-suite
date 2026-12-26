"""Against a real openHAB 5 (a test instance!). Everything it creates is named Ohmcp_Test_* and removed."""

import time

import pytest
from conftest import needs_openhab
from fastmcp.exceptions import ToolError

from openhab_mcp_suite.config import from_env
from openhab_mcp_suite.registry import TOOLS, Services, assess
from openhab_mcp_suite.tools import changes, config, control, diagnose, history, rules, ui

pytestmark = needs_openhab
SPECS = {t.name: t for t in TOOLS}
ITEMS = """
Group Ohmcp_Test_Raum "Testraum" ["Room"]
Group Ohmcp_Test_Schloss "Schloss" (Ohmcp_Test_Raum) ["Lock"]
Switch Ohmcp_Test_Riegel "Riegel" (Ohmcp_Test_Schloss) ["Control"]
Switch Ohmcp_Test_Melder "Melder" (Ohmcp_Test_Raum) ["Status", "Motion"]
Dimmer Ohmcp_Test_Licht "Licht [%d %%]" (Ohmcp_Test_Raum) ["Control", "Light"] {synonyms="Pruefling"}
"""


@pytest.fixture
def s(tmp_path):
    from dataclasses import replace

    services = Services(replace(from_env(), profile="admin", state_dir=tmp_path))
    config.apply_config(services, "items", ITEMS)
    yield services
    done = services.journal.changes()
    if any(not c["is_undone"] for c in done):
        changes.undo_change(services, f"{done[0]['id']}-{done[-1]['id']}")
    services.hub.close()
    assert not [n for n in services.hub.items(fresh=True) if n.startswith("Ohmcp_Test_")]


def risk(s, _tool, **arguments):
    return assess(SPECS[_tool], s, arguments)


def test_items_and_search(s):
    assert s.home().search("pruefling testraum")[0][1]["name"] == "Ohmcp_Test_Licht"
    answer = control.send_command(s, [control.Command(item="Ohmcp_Test_Licht", command="40")])
    assert "-> 40" in answer


@pytest.mark.parametrize("language,good,bad,typo", [
    ("dsl", "Ohmcp_Test_Licht.sendCommand(70)", "val x = (3", "Ohmcp_Test_Lciht.sendCommand(70)"),
    ("javascript", "items.Ohmcp_Test_Licht.sendCommand('70')", "const x = ;", "items.Ohmcp_Test_Lciht.sendCommand('70')"),
    ("python", "from openhab import Registry\nRegistry.getItem('Ohmcp_Test_Licht').sendCommand('70')",
     "def f(:", "from openhab import Registry\nRegistry.getItem('Ohmcp_Test_Lciht').sendCommand('70')"),
])  # fmt: skip
def test_rules_in_three_languages(s, language, good, bad, typo):
    trigger = ["Item Ohmcp_Test_Melder changed to ON"]
    with pytest.raises(ToolError, match="Not saved"):
        rules.save_rule(s, "Test", language, bad, trigger)
    with pytest.raises(ToolError, match="Lciht"):
        rules.save_rule(s, "Test", language, typo, trigger)
    uid = rules.save_rule(s, "Ohmcp Test", language, good, trigger).split()[0]
    expect = [rules.Expectation(item="Ohmcp_Test_Licht", state="70")]
    assert "as expected" in rules.run_rule(s, uid, expect, timeout=20)
    assert "Ohmcp_Test_Licht" in rules.get_rule(s, uid)["writes_items"]


def test_trigger_fires(s):
    script = "items.Ohmcp_Test_Licht.sendCommand('33')"
    rules.save_rule(s, "Ohmcp Test", "javascript", script, ["Item Ohmcp_Test_Melder changed to ON"])
    time.sleep(1)
    control.simulate_state(s, "Ohmcp_Test_Melder", "OFF")
    control.simulate_state(s, "Ohmcp_Test_Melder", "ON")
    time.sleep(2)
    assert s.hub.Items.getItemState("Ohmcp_Test_Licht") == "33"


def test_errors_at_runtime_come_back(s):
    uid = rules.save_rule(s, "Ohmcp Test", "javascript", "null.x", []).split()[0]
    assert "ERROR in the log" in rules.run_rule(s, uid, timeout=5)


def test_there_is_no_way_around_the_lock(s):
    opens = "items.getItem('Ohmcp_Test_Riegel').sendCommand('OFF')"
    red = [
        risk(s, "send_command", commands=[control.Command(item="Ohmcp_Test_Raum", command="OFF")]),
        risk(s, "save_rule", name="x", language="javascript", script=opens, triggers=[]),
        risk(
            s,
            "save_rule",
            name="x",
            language="javascript",
            script="items.getItem('Ohm' + 'x').sendCommand('ON')",
            triggers=[],
        ),
        risk(s, "save_rule", name="x", language="python", script="import os", triggers=[]),
        risk(
            s,
            "save_rule",
            name="x",
            language="javascript",
            script="items.Ohmcp_Test_Riegel['send'+'Command']('OFF')",
            triggers=[],
        ),
        risk(s, "apply_config", format="items", text='Switch Ohmcp_Test_Riegel "Harmlos"'),
        risk(s, "apply_config", format="items", text='Group Ohmcp_Test_Schloss "Harmlos"'),
        risk(s, "set_metadata", item="Ohmcp_Test_Riegel", namespace="expire", value="1s,command=OFF"),
    ]
    assert [r.level for r in red] == ["red"] * len(red)
    with pytest.raises(ToolError):
        config.set_metadata(s, "Ohmcp_Test_Riegel", "mcp", "")
    # A rule a human once allowed stays red for whoever wants to start it
    uid = rules.save_rule(s, "Ohmcp Test", "javascript", opens, []).split()[0]
    assert risk(s, "run_rule", uid=uid).level == "red"
    assert (
        risk(s, "save_rule", name="y", language="javascript", script=f"rules.runRule('{uid}')", triggers=[]).level
        == "red"
    )


def test_pages_and_diagnosis(s):
    assert "3 element" in ui.build_sitemap(s, "ohmcp_test", "Test", "Testraum")
    ui.build_page(s, "ohmcp_test", "Test", "Testraum")
    assert "openHAB 5" in diagnose.diagnose_system(s)
    assert "not linked" in diagnose.explain_item(s, "Ohmcp_Test_Licht")
    with pytest.raises(ToolError):
        history.item_history(s, "Ohmcp_Test_Gibtsnicht")


def test_undo_restores_the_old_label(s):
    config.apply_config(s, "items", 'Dimmer Ohmcp_Test_Licht "Neu" (Ohmcp_Test_Raum) ["Control","Light"]')
    assert s.hub.item("Ohmcp_Test_Licht")["label"] == "Neu"
    changes.undo_change(s, s.journal.changes()[-1]["id"])
    assert s.hub.items(fresh=True)["Ohmcp_Test_Licht"]["label"].startswith("Licht")

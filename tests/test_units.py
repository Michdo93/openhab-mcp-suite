"""Everything that works without openHAB."""

from datetime import datetime, timedelta

import pytest
from conftest import HOUSE

from openhab_mcp_suite.checks import check_command, script_facts
from openhab_mcp_suite.config import ConfigError, Policy, from_env, load_policy
from openhab_mcp_suite.forecast import cheapest_block, days_until, hourly_profile
from openhab_mcp_suite.guard import Approvals, call_key, protected_targets
from openhab_mcp_suite.journal import MASK, mask
from openhab_mcp_suite.registry import selected
from openhab_mcp_suite.semantics import Home, fold

ITEMS = {i["name"]: i for i in HOUSE}


@pytest.mark.parametrize("name,command,fine", [
    ("Flur_Licht", "ON", True), ("Flur_Licht", "AN", False), ("Kueche_Licht", "50", True),
    ("Kueche_Licht", "150", False), ("Heizung", "21.5 °C", True), ("Heizung", "40", False),
    ("Messwert", "1", False), ("Kueche_Fenster", "OPEN", False), ("Geheim", "egal", True),
])  # fmt: skip
def test_commands(name, command, fine):
    assert (check_command(ITEMS[name], command) is None) == fine


def test_everyday_words():
    home = Home(ITEMS)
    assert home.search("Licht Küche")[0][1]["name"] == "Kueche_Licht"
    assert home.search("light kitchen")[0][1]["name"] == "Kueche_Licht"
    assert home.search("Waschmaschine") == []
    assert home.find_location("kuche")["name"] == "Kueche"
    assert fold("KücheLicht_Süd") == "kueche licht sued"


def test_protection_reaches_equipment_and_groups():
    policy = Policy()
    assert protected_targets(["Flur_Licht"], ITEMS, policy) == []
    assert protected_targets(["Flur_Riegel"], ITEMS, policy)  # the point of a lock
    assert protected_targets(["Flur"], ITEMS, policy)  # a group that contains the lock
    assert protected_targets(["Heizung"], ITEMS, Policy(protected_items=["Heiz*"]))


def test_groups_in_a_circle_end():
    items = {n: {"name": n, "type": "Group", "groupNames": [o]} for n, o in (("a", "b"), ("b", "a"))}
    assert protected_targets(["a"], items, Policy()) == []


def test_approval_is_for_one_call_once(tmp_path):
    approvals = Approvals(tmp_path)
    key = call_key("send_command", {"x": 1})
    code = approvals.request(key, "?")
    assert approvals.request(key, "?") == code  # asking again does not flood the list
    assert not approvals.consume(key)
    approvals.approve(code)
    assert not approvals.consume(call_key("send_command", {"x": 2}))
    assert approvals.consume(key)
    assert not approvals.consume(key)


def test_broken_policy_is_an_error(tmp_path):
    file = tmp_path / "policy.toml"
    file.write_text("protected_item = ['x']")
    with pytest.raises(ConfigError):
        load_policy(file)
    with pytest.raises(ConfigError):
        from_env({"OHMCP_PROFILE": "root", "OHMCP_STATE_DIR": str(tmp_path)})


def test_profiles_limit_the_tools(make):
    names = {p: {t.name for t in selected(make(p).settings)} for p in ("read", "control", "admin")}
    assert "send_command" not in names["read"]
    assert "send_command" in names["control"] and "save_rule" not in names["control"]
    assert names["read"] < names["control"] < names["admin"]


def test_secrets_are_masked():
    assert mask({"a": [{"apiKey": "x", "host": "y"}], "password": ""}) == {
        "a": [{"apiKey": MASK, "host": "y"}], "password": "",
    }  # fmt: skip


def test_script_facts():
    class Hub:
        def items(self):
            return ITEMS

    js = "items.Flur_Riegel.sendCommand('OFF'); items.getItem('Nix').postUpdate('1');"
    facts = script_facts(Hub(), "javascript", js)
    assert facts["writes"] == ["Flur_Riegel", "Nix"] and facts["missing"] == ["Nix"]
    assert script_facts(Hub(), "javascript", "items.getItem('Fl' + x).sendCommand('ON')")["dynamic"] == 1
    assert script_facts(Hub(), "python", "import os\nos.system('x')")["risky"]


NOON = datetime(2026, 12, 7, 12)  # a Monday


def test_battery_trend():
    points = [(NOON + timedelta(days=d), 50.0 - d) for d in range(20)]
    assert days_until(points, 10) == pytest.approx(21)
    assert days_until([(t, 80.0) for t, _ in points], 10) is None
    renewed = points + [(NOON + timedelta(days=20 + d), 100.0 - 2 * d) for d in range(10)]
    assert days_until(renewed, 10) == pytest.approx(36)


def test_usual_course():
    points = [(NOON + timedelta(hours=h), float((NOON + timedelta(hours=h)).hour)) for h in range(24 * 10)]
    ((moment, mean, *_),) = hourly_profile(points, [NOON + timedelta(days=14, hours=3)])
    assert moment.hour == 15 and mean == pytest.approx(15)
    assert hourly_profile(points[:30], [NOON]) == []


def test_cheapest_block():
    prices = [(NOON + timedelta(hours=h), p) for h, p in enumerate([5, 4, 1, 2, 9])]
    start, average, first = cheapest_block(prices, timedelta(hours=2))
    assert (start.hour, average, first) == (14, 1.5, 4.5)
    assert cheapest_block(prices, timedelta(hours=6)) is None

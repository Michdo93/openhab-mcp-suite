import copy
import os

import pytest

from openhab_mcp_suite.config import Policy, Settings
from openhab_mcp_suite.registry import Services


def item(name, kind="Switch", groups=(), tags=(), semantics="", config=None, **more):
    metadata = {"semantics": {"value": semantics, "config": config or {}}} if semantics else {}
    return {
        "name": name,
        "type": kind,
        "label": more.pop("label", name),
        "state": more.pop("state", "OFF"),
        "groupNames": list(groups),
        "tags": list(tags),
        "metadata": metadata,
        "editable": True,
        **more,
    }


HOUSE = [
    item("Flur", "Group", tags=["Corridor"], semantics="Location_Indoor_Corridor", label="Flur"),
    item("Kueche", "Group", tags=["Kitchen"], semantics="Location_Indoor_Room_Kitchen", label="Küche"),
    item("Flur_Schloss", "Group", ["Flur"], ["Lock"], "Equipment_Lock", {"hasLocation": "Flur"}),
    item("Flur_Riegel", "Switch", ["Flur_Schloss"], ["Control"], "Point_Control", {"isPointOf": "Flur_Schloss"}),
    item("Flur_Licht", "Switch", ["Flur", "gLichter"], ["Switch", "Light"], "Point_Control_Switch", {"hasLocation": "Flur"}, label="Licht"),
    item("Kueche_Licht", "Dimmer", ["Kueche", "gLichter"], ["Control", "Light"], "Point_Control", {"hasLocation": "Kueche"}, label="Deckenlicht [%d %%]"),
    item("Kueche_Fenster", "Contact", ["Kueche"], ["Status"], "Point_Status", {"hasLocation": "Kueche"}, state="CLOSED"),
    item("Heizung", "Number:Temperature", stateDescription={"minimum": 5, "maximum": 28}),
    item("Messwert", "Number", stateDescription={"readOnly": True}),
    item("gLichter", "Group", groupType="Switch"),
    item("gAlles", "Group"),
    item("Geheim", "String"),
]  # fmt: skip


class FakeHub:
    """Only the item list; anything that would need openHAB fails loudly."""

    def __init__(self):
        self._items = {i["name"]: copy.deepcopy(i) for i in HOUSE}
        self.events = []

    def items(self, fresh=False):
        return self._items

    def item(self, name):
        return self._items[name]


@pytest.fixture
def make(tmp_path):
    def build(profile="admin", approval="ask", policy=None, hub=None):
        settings = Settings(profile=profile, approval=approval, state_dir=tmp_path, policy=policy or Policy())
        return Services(settings, hub or FakeHub())

    return build


needs_openhab = pytest.mark.skipif("OPENHAB_URL" not in os.environ, reason="set OPENHAB_URL and OPENHAB_TOKEN")

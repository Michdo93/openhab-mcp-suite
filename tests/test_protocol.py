"""The gate as a client sees it, in both protocol eras, without openHAB."""

import json

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.exceptions import ToolError

from openhab_mcp_suite.config import Policy
from openhab_mcp_suite.server import build_server

DOOR = {"commands": [{"item": "Flur_Riegel", "command": "OFF"}]}


def server(services):
    from conftest import FakeHub

    class Items:
        sent = []

        def sendCommand(self, item, command):
            self.sent.append((item, command))
            services.hub.items()[item]["state"] = command
            return {"message": "OK"}

        def getItemState(self, item):
            return services.hub.items()[item]["state"]

    FakeHub.Items = Items()
    Items.sent.clear()
    return build_server(services.settings, services=services), Items.sent


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("answer,opened", [("yes", True), ("no", False), ("cancel", False)])
async def test_a_human_decides_about_doors(make, mode, answer, opened):
    mcp, sent = server(make())
    asked = []

    async def human(message, response_type, params, context):
        asked.append(message)
        if answer == "cancel":
            return ElicitResult(action="cancel")
        field = "allow" if "allow" in json.dumps(params.requested_schema) else "value"
        return ElicitResult(action="accept", content={field: answer == "yes"})

    async with Client(mcp, elicitation_handler=human, mode=mode) as client:
        if opened:
            await client.call_tool("send_command", DOOR)
        else:
            with pytest.raises(ToolError, match="did not agree"):
                await client.call_tool("send_command", DOOR)
    assert len(asked) == 1 and "Lock" in asked[0]
    assert sent == ([("Flur_Riegel", "OFF")] if opened else [])


async def test_without_a_dialog_the_terminal_decides(make):
    services = make()
    mcp, sent = server(services)
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="ohmcp approve"):
            await client.call_tool("send_command", DOOR)
        assert sent == []
        (code,) = services.approvals.pending()
        services.approvals.approve(code)
        other = {"commands": [{"item": "Flur_Riegel", "command": "ON"}]}
        with pytest.raises(ToolError, match="ohmcp approve"):
            await client.call_tool("send_command", other)
        await client.call_tool("send_command", DOOR)
    assert sent == [("Flur_Riegel", "OFF")]


async def test_all_or_nothing(make):
    mcp, sent = server(make())
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="Nothing was sent"):
            await client.call_tool("send_command", {"commands": [
                {"item": "Flur_Licht", "command": "ON"}, {"item": "Kueche_Licht", "command": "999"}]})  # fmt: skip
    assert sent == []


async def test_hidden_items_do_not_exist(make):
    mcp, _ = server(make(policy=Policy(hidden_items=["Geheim"])))
    async with Client(mcp) as client:
        with pytest.raises(ToolError, match="no item"):
            await client.call_tool("get_item", {"name": "Geheim"})
        found = await client.call_tool("find_items", {"query": "geheim"})
        assert "Nothing found" in found.content[0].text


async def test_everything_is_logged(make):
    services = make()
    mcp, _ = server(services)
    async with Client(mcp) as client:
        await client.call_tool("find_items", {"query": "licht"})
        with pytest.raises(ToolError):
            await client.call_tool("send_command", DOOR)
    first, second = services.journal.audits()
    assert (first["tool"], first["risk"], first["result"]) == ("find_items", "green", "ok")
    assert second["risk"] == "red" and second["result"].startswith("refused")


async def test_descriptions_are_complete(make):
    async with Client(server(make())[0]) as client:
        for tool in await client.list_tools():
            assert tool.description and len(tool.description) < 900, tool.name
            assert tool.annotations is not None, tool.name


async def test_http_tokens(make, tmp_path):
    from fastmcp.server.auth import AccessToken

    from openhab_mcp_suite.tokens import StoredTokens, TokenStore

    store = TokenStore(tmp_path)
    token = store.add("tablet", "read")
    assert token not in store.file.read_text()
    verifier = StoredTokens(store)
    access = await verifier.verify_token(token)
    assert isinstance(access, AccessToken) and access.scopes == ["read"]
    assert await verifier.verify_token("ohmcp_wrong") is None
    store.remove("tablet")
    assert await verifier.verify_token(token) is None

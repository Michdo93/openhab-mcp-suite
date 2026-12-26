# openhab-mcp-suite

A [Model Context Protocol](https://modelcontextprotocol.io) server that lets AI assistants **run, set up, repair and explain** an openHAB smart home, and that knows when to ask a human first.

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20coffee-Michdo93-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/Michdo93)

> *"I have a new lamp for the study."* - The assistant finds the binding, installs it, takes the device from the inbox, puts it into the right room, builds a page for the phone, writes the rule for the evening, tests it, and can take all of it back.

Works with openHAB 5 and every MCP client that speaks stdio or Streamable HTTP: Claude Desktop, Claude Code, Codex, Open WebUI, your own agents. Supports protocol revision 2026-07-28 and older handshake clients.

## What is different

| | |
|---|---|
| **Risk levels in code** | Green reads. Yellow switches and configures. Red (locks, garage doors, alarms, deleting, risky scripts) needs a human, through a dialog in the client or `ohmcp approve` in a terminal. The model cannot talk its way past it. |
| **No detours** | A command to a group that contains the lock, a rule that opens the door, a second item on the lock's channel, relabelling the lock: all red. |
| **Checked by openHAB itself** | Items, Things, sitemaps and rule scripts are parsed and compiled by openHAB's own engines *before* anything is saved. Rules DSL, JavaScript and Python. |
| **Proof instead of "done"** | `send_command` reports the state afterwards, `run_rule` compares expected states and returns errors from the log. |
| **Undo** | Every configuration change has an ID. `undo_change c3-c9` restores the state before. |
| **Finds the cause** | `diagnose_system` and `explain_item` use [openhab-wtf](https://github.com/Michdo93/openhab-wtf). |
| **Small when needed** | `--tools mini` offers five tools for local models with a small context. |

Built on [python-openhab-rest-client](https://github.com/Michdo93/python-openhab-rest-client), [openhab-test-suite](https://github.com/Michdo93/openhab-test-suite) and [FastMCP](https://gofastmcp.com).

## Quick start

```bash
pipx install openhab-mcp-suite          # or: python3 -m venv .venv && .venv/bin/pip install openhab-mcp-suite
export OPENHAB_URL=http://localhost:8080
export OPENHAB_TOKEN=oh.mcp.xxxxxxxx    # Main UI > profile > API tokens; admin user for setup and logs
ohmcp check
```

In Windows PowerShell, set the variables like this instead:

```powershell
$env:OPENHAB_URL = "http://localhost:8080"
$env:OPENHAB_TOKEN = "oh.mcp.xxxxxxxx"
```

**Claude Desktop** (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "openhab": {
      "command": "ohmcp",
      "args": ["serve", "--profile", "control"],
      "env": { "OPENHAB_URL": "http://localhost:8080", "OPENHAB_TOKEN": "oh.mcp.xxxxxxxx" }
    }
  }
}
```

**Claude Code:** `claude mcp add openhab -e OPENHAB_URL=... -e OPENHAB_TOKEN=... -- ohmcp serve --profile admin`

**Codex** (`~/.codex/config.toml`):

```toml
[mcp_servers.openhab]
command = "ohmcp"
args = ["serve", "--profile", "admin"]
env = { OPENHAB_URL = "http://localhost:8080", OPENHAB_TOKEN = "oh.mcp.xxxxxxxx" }
```

**Open WebUI and other network clients:**

```bash
ohmcp token add openwebui --profile control     # prints the token once
ohmcp serve --http --host 0.0.0.0 --port 8765 --allowed-host homeserver.local:8765
```

Then add `http://homeserver.local:8765/mcp` as *MCP (Streamable HTTP)* with that bearer token. There is no TLS in the server; put a reverse proxy in front if the traffic leaves your own network.

## Profiles and tools

| Profile | May |
|---|---|
| `read` | look, search, history, diagnosis |
| `control` (default) | also send commands, speak, run rules |
| `admin` | also add-ons, Things, items, rules, pages, undo |

| Toolset | Tools |
|---|---|
| `home` | home_overview, find_items, get_item, recent_events, send_command, say |
| `history` | item_history, predict_item, battery_report, cheapest_hours |
| `setup` | search_addons, install_addon, uninstall_addon, discover_devices, list_things, get_thing, describe_thing_type, add_thing, configure_thing, enable_thing, delete_thing, equip_thing, check_config, apply_config, delete_item, link_item, set_metadata, export_config |
| `rules` | list_rules, get_rule, check_rule, save_rule, run_rule, enable_rule, delete_rule |
| `ui` | build_sitemap, build_page |
| `diagnose` | diagnose_system, explain_item, audit_model, read_log, set_log_level |
| `changes` | list_changes, undo_change |
| `test` | simulate_state |

`--tools auto` (default) offers `home` and `history`, with profile `admin` everything. `--tools mini` offers home_overview, find_items, get_item, send_command and item_history. Also: resources `openhab://home`, `openhab://item/{name}`, `openhab://guide/{topic}` and the prompts `new_device`, `new_rule`, `check_home`.

## House rules

`~/.openhab-mcp-suite/policy.toml` (see [policy.example.toml](policy.example.toml)):

```toml
protected_items = ["Heizung_Notaus", "Pool_*"]   # always ask
hidden_items = ["*_Code", "Anwesenheit_*"]        # do not exist for the AI
approve_every_rule = true
```

An item can also be protected in openHAB with the metadata `mcp="protected"`. Only you can set it, not the AI.

## Settings

| Variable | Default | |
|---|---|---|
| `OPENHAB_URL` | `http://localhost:8080` | |
| `OPENHAB_TOKEN`, `OPENHAB_TOKEN_FILE` | | API token or a file with it |
| `OHMCP_PROFILE` | `control` | `read`, `control`, `admin` |
| `OHMCP_TOOLS` | `auto` | `auto`, `all`, `mini` or toolsets separated by commas |
| `OHMCP_APPROVAL` | `ask` | `ask`: dialog, else terminal. `cli`: always terminal. `off`: never ask (test systems only) |
| `OHMCP_STATE_DIR` | `~/.openhab-mcp-suite` | tokens, approvals, audit log, journal |
| `OHMCP_POLICY` | `policy.toml` in there | |

`ohmcp log` shows who called what, including refused calls.

## Limits you should know

- The analysis of rule scripts reads source code; it does not prove what a script does. Computed item names and risky functions count as red, but a determined attacker may find a disguise. If that matters, set `approve_every_rule = true` or use the profile `control`.
- `undo_change` restores configuration, not states, and only for objects openHAB can edit. Things, items and rules from files stay untouched.
- The journal contains configurations as they were, including secrets, readable only for the user who runs the server.
- `recent_events` starts when the server starts. For older data use persistence.
- `predict_item` and `battery_report` are statistics, not knowledge.

## Development

```bash
pip install -e ".[test]"
pytest                                   # without openHAB
OPENHAB_URL=... OPENHAB_TOKEN=... pytest # also against a test instance
```

A new tool is a plain function with `@tool(toolset, risk=...)` in `openhab_mcp_suite/tools`.

The book **"openHAB & MCP-Server"** (German) explains the design step by step; its examples are in [openHAB-MCP-Server-Examples](https://github.com/Michdo93/openHAB-MCP-Server-Examples).

## License

[MIT](LICENSE)

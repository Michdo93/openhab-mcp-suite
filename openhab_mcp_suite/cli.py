"""The command ``ohmcp``."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace

from . import __version__
from .config import APPROVAL_MODES, PROFILES, ConfigError, from_env


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ohmcp", description="MCP server for openHAB. Settings come from OPENHAB_URL, OPENHAB_TOKEN and OHMCP_*."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve", help="start the server (default)")
    serve.add_argument("--http", action="store_true", help="Streamable HTTP instead of stdio")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument(
        "--allowed-host", action="append", default=[], help="name clients use, e.g. homeserver.local:8765"
    )
    serve.add_argument("--profile", choices=PROFILES)
    serve.add_argument("--tools", help="auto, all, mini or toolsets: home,history,setup,rules,ui,diagnose,changes,test")
    serve.add_argument("--approval", choices=APPROVAL_MODES)
    commands.add_parser("check", help="test the connection and show what the server would offer")
    approve = commands.add_parser("approve", help="agree to a pending red call")
    approve.add_argument("code", nargs="?", help="empty: list pending calls")
    token = commands.add_parser("token", help="manage tokens for HTTP")
    token.add_argument("action", choices=("add", "list", "remove"))
    token.add_argument("name", nargs="?")
    token.add_argument("--profile", choices=PROFILES, default="read")
    log = commands.add_parser("log", help="show the audit log")
    log.add_argument("-n", type=int, default=20)
    args = parser.parse_args(argv)
    try:
        settings = from_env()
        return {"approve": _approve, "token": _token, "log": _log, "check": _check}.get(args.command, _serve)(
            args, settings
        )
    except (ConfigError, ValueError) as err:
        print(f"ohmcp: {err}", file=sys.stderr)
        return 2


def _serve(args, settings) -> int:
    from .server import build_server

    chosen = {k: v for k in ("profile", "tools", "approval") if (v := getattr(args, k, None))}
    settings = replace(settings, **chosen)
    if not getattr(args, "http", False):
        build_server(settings).run(transport="stdio", show_banner=False)
        return 0
    from .tokens import StoredTokens, TokenStore

    store = TokenStore(settings.state_dir)
    if not store.load():
        raise ConfigError("HTTP needs at least one token: ohmcp token add NAME --profile control")
    hosts = args.allowed_host or None
    build_server(settings, auth=StoredTokens(store)).run(
        transport="http", host=args.host, port=args.port, show_banner=False, allowed_hosts=hosts
    )
    return 0


def _check(args, settings) -> int:
    from fastmcp.exceptions import ToolError

    from .registry import Services, selected
    from .server import build_server

    s = Services(settings)
    try:
        info = s.hub.Systeminfo.getSystemInfo()
        items = s.hub.items()
    except ToolError as err:
        print(err, file=sys.stderr)
        return 3
    build_server(settings, services=s)
    version = s.hub.client.get("/")["runtimeInfo"]["version"]
    print(f"openHAB {version} at {settings.url}, {len(items)} items")
    admin = isinstance(info, dict) and "systemInfo" in info
    print("The openHAB token belongs to " + ("an administrator" if admin else "a user without administrator rights"))
    print(f"Profile {settings.profile}, approval {settings.approval}, {len(selected(settings))} tools:")
    for spec in selected(settings):
        risk = spec.risk if isinstance(spec.risk, str) else "depends"
        print(f"  {spec.name:<18} {spec.toolset:<9} {risk}")
    return 0


def _approve(args, settings) -> int:
    from .guard import Approvals

    approvals = Approvals(settings.state_dir)
    if not args.code:
        for code, entry in approvals.pending().items():
            print(f"{code}  {entry['text']}\n")
        return 0
    text = approvals.approve(args.code)
    if text is None:
        print("No such pending call (they expire after ten minutes).", file=sys.stderr)
        return 1
    print(f"Approved once: {text}")
    return 0


def _token(args, settings) -> int:
    from .tokens import TokenStore

    store = TokenStore(settings.state_dir)
    if args.action == "list":
        for name, entry in store.load().items():
            print(f"{name:<20} {entry['profile']}")
        return 0
    if not args.name:
        raise ValueError("a name is needed")
    if args.action == "remove":
        return 0 if store.remove(args.name) else 1
    print(store.add(args.name, args.profile))
    print("Shown only now. Clients send it as: Authorization: Bearer <token>", file=sys.stderr)
    return 0


def _log(args, settings) -> int:
    from .journal import Journal

    for e in Journal(settings.state_dir).audits(args.n):
        arguments = json.dumps(e.get("arguments"), ensure_ascii=False, default=str)
        print(f"{e['time'][:19]} {e.get('by')}: {e['tool']} {arguments[:120]} [{e.get('risk', '-')}] {e.get('result')}")
    return 0

"""openHAB's log over its WebSocket. The REST API only knows the log levels, not the messages."""

from __future__ import annotations

import base64
import json
import time

from fastmcp.exceptions import ToolError
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .hub import Hub


def read_logs(hub: Hub, since: float = 0) -> list[dict]:
    """Buffered log entries, oldest first: time, level, logger, message."""
    url = hub.settings.url.replace("http", "ws", 1) + "/ws/logs"
    token = base64.b64encode((hub.settings.token or "").encode()).decode().rstrip("=")
    protocols = [f"org.openhab.ws.accessToken.base64.{token}", "org.openhab.ws.protocol.default"]
    entries: list[dict] = []
    try:
        with connect(url, subprotocols=protocols, open_timeout=10, max_size=None) as socket:
            socket.send(json.dumps({"timeStart": int(since * 1000)}))
            while True:
                try:
                    batch = json.loads(socket.recv(timeout=1.5 if not entries else 0.3))
                except TimeoutError:
                    break
                entries += batch if isinstance(batch, list) else [batch]
    except (OSError, WebSocketException, ValueError) as err:
        raise ToolError(f"The log is not readable (administrator token needed): {err}") from err
    return [
        {
            "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["unixtime"] / 1000)),
            "level": e.get("level", ""),
            "logger": e.get("loggerName", ""),
            "message": e.get("message", ""),
        }
        for e in entries
        if e.get("unixtime", 0) >= since * 1000
    ]

"""One place that talks to openHAB: client, error handling, item cache, event buffer."""

from __future__ import annotations

import contextlib
import io
import json
import threading
import time
from collections import deque
from typing import Any

import openhab
import requests
from fastmcp.exceptions import ToolError
from openhab.SSE import iterSSEEvents

from .config import Settings

JSON = {"Content-Type": "application/json"}
CACHE_WITHOUT_EVENTS = 5  # seconds an item list may be reused while the event stream is down
RELOAD_AFTER = 300


def ok(response: Any) -> Any:
    """The REST client reports HTTP errors as {"error": ...}. A tool must not pass that off as a result."""
    if isinstance(response, dict) and set(response) == {"error"}:
        raise ToolError(f"openHAB: {response['error']}")
    return response


class Hub:
    """Lazily built API classes of python-openhab-rest-client plus a live item cache.

    ``hub.Items``, ``hub.Rules``, ``hub.Things`` ... are instances of the classes of the same name.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.RLock()
        self._client = None
        self._apis: dict[str, Any] = {}
        self._items: dict[str, dict] = {}
        self._loaded = 0.0
        self._dirty = True
        self._live = False
        self._listener: threading.Thread | None = None
        self._stop = threading.Event()
        self.events: deque[dict] = deque(maxlen=5000)

    # -- connection -------------------------------------------------------------------------

    @property
    def client(self) -> openhab.OpenHABClient:
        with self._lock:
            if self._client is None:
                # The client prints connection problems; stdout belongs to the MCP transport
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    client = openhab.OpenHABClient(self.settings.url, token=self.settings.token, timeout=30)
                if not client.isLoggedIn:
                    raise ToolError(
                        f"openHAB is not reachable at {self.settings.url}: {output.getvalue().strip()[:300]}"
                    )
                self._client = client
            return self._client

    def __getattr__(self, name: str) -> Any:
        if not name[:1].isupper() or not hasattr(openhab, name):
            raise AttributeError(name)
        with self._lock:
            if name not in self._apis:
                self._apis[name] = getattr(openhab, name)(self.client)
            return self._apis[name]

    def call(self, method: str, path: str, data: Any = None, headers: dict = None, params=None):
        """For the few endpoints that the client library does not wrap yet."""
        kwargs: dict[str, Any] = {"headers": headers, "params": params}
        if method in ("post", "put"):
            kwargs["data"] = data if isinstance(data, str) or data is None else json.dumps(data)
            if not isinstance(data, str) and data is not None:
                kwargs["headers"] = {**JSON, **(headers or {})}
        try:
            return getattr(self.client, method)(path, **kwargs)
        except requests.exceptions.HTTPError as err:
            text = str(err)
            raise ToolError("openHAB: " + (text[text.find(" (") + 2 : -1] if " (" in text else text)) from err
        except requests.exceptions.RequestException as err:
            raise ToolError(f"openHAB does not answer: {err}") from err

    # -- items ------------------------------------------------------------------------------

    def items(self, fresh: bool = False) -> dict[str, dict]:
        """All items by name. States are kept current by the event stream."""
        self._listen()
        with self._lock:
            age = time.monotonic() - self._loaded
            limit = RELOAD_AFTER if self._live else CACHE_WITHOUT_EVENTS
            if fresh or self._dirty or age > limit:
                self._dirty = False
                listed = ok(self.Items.getItems(metadata=".*"))
                if not isinstance(listed, list):
                    raise ToolError("openHAB returned no item list. Is the API token valid?")
                self._items = {i["name"]: i for i in listed}
                self._loaded = time.monotonic()
            return self._items

    def item(self, name: str) -> dict:
        items = self.items()
        if name not in items:
            items = self.items(fresh=True)
        if name not in items:
            import difflib

            close = difflib.get_close_matches(name, items, n=3, cutoff=0.5)
            hint = f" Did you mean {', '.join(close)}?" if close else " Use find_items."
            raise ToolError(f"There is no item {name!r}.{hint}")
        return items[name]

    def touch(self) -> None:
        """Forget cached items after a change of the configuration."""
        self._dirty = True

    # -- events -----------------------------------------------------------------------------

    def _listen(self) -> None:
        with self._lock:
            if self._listener is None:
                self._listener = threading.Thread(target=self._run, name="openhab-events", daemon=True)
                self._listener.start()

    def _run(self) -> None:
        topics = (
            "openhab/items/*/statechanged,openhab/items/*/command,openhab/items/*/added,"
            "openhab/items/*/removed,openhab/items/*/updated,openhab/things/*/statuschanged"
        )
        while not self._stop.is_set():
            try:
                stream = self.Events.getEvents(topics)
                if isinstance(stream, dict):
                    raise OSError(stream.get("error"))
                self._dirty = True  # whatever happened while we were away
                self._live = True
                for event in iterSSEEvents(stream):
                    self._handle(event)
                    if self._stop.is_set():
                        return
            except Exception:  # noqa: BLE001 - a broken stream must never end the listener
                pass
            self._live = False
            self._stop.wait(3)

    def _handle(self, event: dict) -> None:
        kind, payload = event.get("type", ""), event.get("payload") or {}
        subject = event["topic"].split("/")[2]
        if kind in ("ItemAddedEvent", "ItemRemovedEvent", "ItemUpdatedEvent"):
            self._dirty = True
            return
        if kind == "ItemStateChangedEvent":
            known = self._items.get(subject)
            if known is not None:
                known["state"] = str(payload.get("value"))
            text = f"{payload.get('oldValue')} -> {payload.get('value')}"
        elif kind == "ItemCommandEvent":
            text = f"command {payload.get('value')}"
        elif kind == "ThingStatusInfoChangedEvent":
            new, old = payload[0], payload[1]
            text = f"{old.get('status')} -> {new.get('status')}"
        else:
            return
        self.events.append({"time": time.time(), "subject": subject, "text": text})

    def close(self) -> None:
        self._stop.set()

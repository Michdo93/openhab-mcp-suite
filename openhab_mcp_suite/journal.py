"""What happened (audit.jsonl) and how to take it back (journal.jsonl)."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

SECRET = re.compile(r"passw|token|secret|api_?key|credential|^pin$|access_?key|private_?key", re.I)
MASK = "********"


def mask(value: Any) -> Any:
    """Replaces the values of secret-looking keys, at any depth."""
    if isinstance(value, dict):
        return {k: MASK if SECRET.search(str(k)) and v else mask(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


class Journal:
    def __init__(self, state_dir: Path):
        self.audit_file = state_dir / "audit.jsonl"
        self.change_file = state_dir / "journal.jsonl"
        self._lock = threading.Lock()
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _append(self, path: Path, entry: dict) -> None:
        with self._lock, path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        path.chmod(0o600)

    def _read(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        entries = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:  # a line cut off by a crash
                continue
        return entries

    def audit(self, **entry: Any) -> None:
        self._append(self.audit_file, {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **mask(entry)})

    def audits(self, limit: int = 50) -> list[dict]:
        return self._read(self.audit_file)[-limit:]

    # The journal keeps configurations unmasked, otherwise undo would restore asterisks.
    # It stays in the state directory (0600) and is never returned by a tool.
    def record(self, kind: str, key: str, before: Any, after: Any, tool: str) -> str:
        with self._lock:
            number = len(self._read(self.change_file)) + 1
        change = f"c{number}"
        self._append(self.change_file, {
            "id": change, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool,
            "kind": kind, "key": key, "before": before, "after": after,
        })  # fmt: skip
        return change

    def mark_undone(self, change: str) -> None:
        self._append(self.change_file, {"id": f"{change}-undo", "undone": change,
                                        "time": time.strftime("%Y-%m-%d %H:%M:%S")})  # fmt: skip

    def changes(self) -> list[dict]:
        entries = self._read(self.change_file)
        undone = {e["undone"] for e in entries if "undone" in e}
        return [{**e, "is_undone": e["id"] in undone} for e in entries if "undone" not in e]

"""Bearer tokens for the HTTP transport. Only hashes are stored, each token has its own profile."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from pathlib import Path

from fastmcp.server.auth import AccessToken, TokenVerifier


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class TokenStore:
    def __init__(self, state_dir: Path):
        self.file = state_dir / "tokens.json"
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def load(self) -> dict[str, dict]:
        return json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {}

    def _save(self, tokens: dict) -> None:
        self.file.write_text(json.dumps(tokens, indent=1), encoding="utf-8")
        self.file.chmod(0o600)

    def add(self, name: str, profile: str) -> str:
        tokens = self.load()
        if name in tokens:
            raise ValueError(f"A token named {name!r} already exists.")
        # 256 random bits need no slow password hash
        token = "ohmcp_" + secrets.token_urlsafe(32)
        tokens[name] = {"hash": _hash(token), "profile": profile}
        self._save(tokens)
        return token

    def remove(self, name: str) -> bool:
        tokens = self.load()
        found = tokens.pop(name, None) is not None
        self._save(tokens)
        return found


class StoredTokens(TokenVerifier):
    def __init__(self, store: TokenStore):
        super().__init__()
        self.store = store

    async def verify_token(self, token: str) -> AccessToken | None:
        digest = _hash(token)
        for name, entry in self.store.load().items():  # re-read: a removed token is out at once
            if hmac.compare_digest(entry["hash"], digest):
                return AccessToken(token=token, client_id=name, scopes=[entry["profile"]])
        return None

"""Settings. Everything comes from environment variables, nothing from the model."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PROFILES = ("read", "control", "admin")
APPROVAL_MODES = ("ask", "cli", "off")


class ConfigError(Exception):
    """The settings are unusable; the message says what to change."""


@dataclass
class Policy:
    """House rules, usually from ``policy.toml`` in the state directory."""

    protected_items: list[str] = field(default_factory=list)  # shell wildcards
    hidden_items: list[str] = field(default_factory=list)
    protected_tags: list[str] = field(
        default_factory=lambda: [
            "Lock", "LockState", "GarageDoor", "Gate", "AlarmSystem", "AlarmDevice", "Siren",
        ]
    )  # fmt: skip
    denied_tools: list[str] = field(default_factory=list)
    approve_every_rule: bool = False


@dataclass
class Settings:
    url: str = "http://localhost:8080"
    token: str | None = None
    profile: str = "control"
    tools: str = "auto"
    approval: str = "ask"
    state_dir: Path = Path.home() / ".openhab-mcp-suite"
    policy: Policy = field(default_factory=Policy)

    @property
    def toolsets(self) -> set[str]:
        """Names of the enabled toolsets; ``mini`` is a hand-picked handful for small models."""
        if self.tools == "auto":
            return {"home", "history"} if self.profile != "admin" else {"*"}
        if self.tools == "all":
            return {"*"}
        return {part.strip() for part in self.tools.split(",") if part.strip()}


def load_policy(path: Path) -> Policy:
    if not path.exists():
        return Policy()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return Policy(**data)
    except (tomllib.TOMLDecodeError, TypeError) as err:
        # A broken policy must never silently mean "no policy"
        raise ConfigError(f"{path}: {err}") from err


def from_env(env=os.environ) -> Settings:
    token = env.get("OPENHAB_TOKEN")
    if not token and env.get("OPENHAB_TOKEN_FILE"):
        token = Path(env["OPENHAB_TOKEN_FILE"]).read_text(encoding="utf-8").strip()
    state_dir = Path(env.get("OHMCP_STATE_DIR", Path.home() / ".openhab-mcp-suite"))
    settings = Settings(
        url=env.get("OPENHAB_URL", "http://localhost:8080").rstrip("/"),
        token=token,
        profile=env.get("OHMCP_PROFILE", "control"),
        tools=env.get("OHMCP_TOOLS", "auto"),
        approval=env.get("OHMCP_APPROVAL", "ask"),
        state_dir=state_dir,
        policy=load_policy(Path(env.get("OHMCP_POLICY", state_dir / "policy.toml"))),
    )
    if settings.profile not in PROFILES:
        raise ConfigError(f"OHMCP_PROFILE must be one of {', '.join(PROFILES)}")
    if settings.approval not in APPROVAL_MODES:
        raise ConfigError(f"OHMCP_APPROVAL must be one of {', '.join(APPROVAL_MODES)}")
    return settings

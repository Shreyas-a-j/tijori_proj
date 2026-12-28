"""Environment configuration for Tijori Lite."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from tijori_lite.errors import ConfigError

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if value <= 0:
        raise ConfigError(f"{name} must be positive")
    return value


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        raise ConfigError(f"{name} must be a number") from None
    if value <= 0:
        raise ConfigError(f"{name} must be positive")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    lowered = raw.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ConfigError(f"{name} must be 0 or 1")


@dataclass(frozen=True)
class Config:
    """Runtime configuration read from the environment."""

    host: str = "127.0.0.1"
    port: int = 8080
    keys_file: str = "config/keys.yaml"
    policy_path: str = "config/policy.yaml"
    audit_db: str = "data/audit.db"
    upstream_url: str = "http://localhost:9000"
    upstream_api_key: str = field(default="", repr=False)
    max_body_bytes: int = 1_000_000
    neural: bool = False
    upstream_timeout: float = 180.0
    max_upload_bytes: int = 5_000_000
    ui_max_extracted_chars: int = 200_000
    ui_context_chars: int = 12_000


def load_config() -> Config:
    """Read the TIJORI_* environment variables with the contract defaults."""
    host = os.environ.get("TIJORI_HOST", "127.0.0.1").strip() or "127.0.0.1"
    return Config(
        host=host,
        port=_env_int("TIJORI_PORT", 8080),
        keys_file=os.environ.get("TIJORI_KEYS_FILE", "config/keys.yaml"),
        policy_path=os.environ.get("TIJORI_POLICY_PATH", "config/policy.yaml"),
        audit_db=os.environ.get("TIJORI_AUDIT_DB", "data/audit.db"),
        upstream_url=os.environ.get("TIJORI_UPSTREAM_URL", "http://localhost:9000"),
        upstream_api_key=os.environ.get("TIJORI_UPSTREAM_API_KEY", ""),
        max_body_bytes=_env_int("TIJORI_MAX_BODY_BYTES", 1_000_000),
        neural=_env_bool("TIJORI_NEURAL", False),
        upstream_timeout=_env_float("TIJORI_UPSTREAM_TIMEOUT", 180.0),
        max_upload_bytes=_env_int("TIJORI_MAX_UPLOAD_BYTES", 5_000_000),
        ui_max_extracted_chars=_env_int("TIJORI_UI_MAX_EXTRACTED_CHARS", 200_000),
        ui_context_chars=_env_int("TIJORI_UI_CONTEXT_CHARS", 12_000),
    )

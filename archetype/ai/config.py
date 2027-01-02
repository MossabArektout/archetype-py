"""Configuration loading and persistence for optional AI-assisted features.

AI support is strictly opt-in. Settings are merged in this order, with later
sources winning:

1. built-in defaults (disabled, with no endpoint or model)
2. a user-level config file (``ai.toml``, never inside the repository)
3. ``ARCHETYPE_AI_*`` environment variables
4. explicit overrides passed by the CLI

Project files are never read. A hostile ``archetype.toml`` or ``pyproject.toml``
in a repository checkout therefore cannot redirect requests or choose which
environment variable holds the user's key.

API keys are read only from the environment variable named by ``api_key_env``
(``ARCHETYPE_AI_API_KEY`` by default). No key is ever stored on disk.
"""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from archetype.ai.errors import AIConfigError

DEFAULT_API_KEY_ENV = "ARCHETYPE_AI_API_KEY"

_ENV_PREFIX = "ARCHETYPE_AI_"
_ALLOWED_HTTP_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class AIConfig:
    """Resolved AI settings for one project."""

    enabled: bool = False
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = field(default=None, repr=False)
    api_key_env: str = DEFAULT_API_KEY_ENV
    api_key_source: str = "none"
    timeout_seconds: float = 60.0
    max_output_tokens: int = 1500
    temperature: float = 0.0
    max_retries: int = 2
    config_path: Path | None = None

    @property
    def is_ready(self) -> bool:
        """Return whether the client has everything it needs to make a request."""
        return (
            self.enabled
            and bool(self.base_url)
            and bool(self.model)
            and bool(self.api_key)
        )


def user_config_path() -> Path:
    """Return the user-level AI config path for the current platform."""
    override = os.environ.get("ARCHETYPE_AI_CONFIG")
    if override:
        return Path(override).expanduser()

    if os.name == "nt":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        root = Path(base) if base else Path.home() / ".config"
    return root / "archetype" / "ai.toml"


def mask_api_key(api_key: str | None) -> str:
    """Return a display-safe version of an API key."""
    if not api_key:
        return "<not set>"
    if len(api_key) <= 8:
        return "***"
    return f"{api_key[:4]}...{api_key[-4:]}"


def _read_toml(path: Path) -> dict[str, object]:
    try:
        payload = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise AIConfigError(f"Invalid {path.name}: {exc}") from exc
    except OSError as exc:
        raise AIConfigError(f"Unable to read {path.name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise AIConfigError(f"Invalid {path.name}: expected a TOML table/object.")
    return payload


def validate_base_url(base_url: str) -> str:
    """Return ``base_url`` if it is safe to send API keys to."""
    parts = urlsplit(base_url)
    if parts.scheme.lower() == "http" and parts.hostname not in _ALLOWED_HTTP_HOSTS:
        raise AIConfigError(
            f"Refusing insecure base URL {base_url!r}: http:// is only allowed "
            "for localhost, 127.0.0.1 or ::1. Use https:// instead."
        )
    return base_url


def _as_bool(raw: object, *, field_name: str, source: str) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    raise AIConfigError(
        f"Invalid {source} '{field_name}': expected a boolean."
    )


def _as_str(raw: object, *, field_name: str, source: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise AIConfigError(
            f"Invalid {source} '{field_name}': expected a non-empty string."
        )
    return raw.strip()


def _as_int(raw: object, *, field_name: str, source: str, minimum: int = 0) -> int:
    if isinstance(raw, bool):
        raise AIConfigError(
            f"Invalid {source} '{field_name}': expected an integer."
        )
    if isinstance(raw, str):
        try:
            raw = int(raw.strip())
        except ValueError as exc:
            raise AIConfigError(
                f"Invalid {source} '{field_name}': expected an integer."
            ) from exc
    if not isinstance(raw, int) or raw < minimum:
        raise AIConfigError(
            f"Invalid {source} '{field_name}': expected an integer >= {minimum}."
        )
    return raw


def _as_float(raw: object, *, field_name: str, source: str, minimum: float = 0.0) -> float:
    if isinstance(raw, bool):
        raise AIConfigError(
            f"Invalid {source} '{field_name}': expected a number."
        )
    if isinstance(raw, str):
        try:
            raw = float(raw.strip())
        except ValueError as exc:
            raise AIConfigError(
                f"Invalid {source} '{field_name}': expected a number."
            ) from exc
    if not isinstance(raw, (int, float)) or float(raw) < minimum:
        raise AIConfigError(
            f"Invalid {source} '{field_name}': expected a number >= {minimum}."
        )
    return float(raw)


def _apply_table(
    values: dict[str, object],
    table: Mapping[str, object],
    *,
    source: str,
) -> None:
    if "enabled" in table:
        values["enabled"] = _as_bool(table["enabled"], field_name="enabled", source=source)
    if "base_url" in table:
        values["base_url"] = _as_str(table["base_url"], field_name="base_url", source=source)
    if "model" in table:
        values["model"] = _as_str(table["model"], field_name="model", source=source)
    if "api_key_env" in table:
        values["api_key_env"] = _as_str(
            table["api_key_env"], field_name="api_key_env", source=source
        )
    if "timeout_seconds" in table:
        values["timeout_seconds"] = _as_float(
            table["timeout_seconds"], field_name="timeout_seconds", source=source
        )
    if "max_output_tokens" in table:
        values["max_output_tokens"] = _as_int(
            table["max_output_tokens"],
            field_name="max_output_tokens",
            source=source,
            minimum=1,
        )
    if "temperature" in table:
        values["temperature"] = _as_float(
            table["temperature"], field_name="temperature", source=source
        )
    if "max_retries" in table:
        values["max_retries"] = _as_int(
            table["max_retries"], field_name="max_retries", source=source
        )


def _apply_environment(values: dict[str, object]) -> None:
    mapping: dict[str, tuple[str, object]] = {
        "ENABLED": ("enabled", _as_bool),
        "BASE_URL": ("base_url", _as_str),
        "MODEL": ("model", _as_str),
        "API_KEY_ENV": ("api_key_env", _as_str),
        "TIMEOUT": ("timeout_seconds", _as_float),
        "TIMEOUT_SECONDS": ("timeout_seconds", _as_float),
        "MAX_OUTPUT_TOKENS": ("max_output_tokens", _as_int),
        "TEMPERATURE": ("temperature", _as_float),
        "MAX_RETRIES": ("max_retries", _as_int),
    }

    for env_suffix, (field_name, parser) in mapping.items():
        env_name = f"{_ENV_PREFIX}{env_suffix}"
        raw = os.environ.get(env_name)
        if raw is None or not raw.strip():
            continue
        values[field_name] = parser(raw, field_name=env_name, source="environment")


def load_ai_config(
    *,
    include_environment: bool = True,
    overrides: Mapping[str, object] | None = None,
) -> AIConfig:
    """Load and validate the resolved AI configuration.

    Project files are never read. ``include_environment`` may be disabled when
    persisting settings so that environment variables are not stored.
    """
    values: dict[str, object] = {
        "enabled": False,
        "base_url": None,
        "model": None,
        "api_key_env": DEFAULT_API_KEY_ENV,
        "timeout_seconds": 60.0,
        "max_output_tokens": 1500,
        "temperature": 0.0,
        "max_retries": 2,
    }

    config_path = user_config_path()
    if config_path.is_file():
        _apply_table(
            values,
            _read_toml(config_path),
            source=config_path.name,
        )

    if include_environment:
        _apply_environment(values)

    if overrides:
        clean_overrides = {key: value for key, value in overrides.items() if value is not None}
        _apply_table(
            values,
            clean_overrides,
            source="command line",
        )

    raw_base_url = values.get("base_url")
    base_url = str(raw_base_url) if raw_base_url else None
    if base_url is not None:
        validate_base_url(base_url)
    raw_model = values.get("model")
    model = str(raw_model) if raw_model else None

    api_key_env = str(values["api_key_env"])
    env_key = os.environ.get(api_key_env)
    if env_key and env_key.strip():
        api_key = env_key.strip()
        key_source = f"environment ({api_key_env})"
    else:
        api_key = None
        key_source = "none"

    return AIConfig(
        enabled=bool(values["enabled"]),
        base_url=base_url,
        model=model,
        api_key=api_key,
        api_key_env=api_key_env,
        api_key_source=key_source,
        timeout_seconds=float(values["timeout_seconds"]),
        max_output_tokens=int(values["max_output_tokens"]),
        temperature=float(values["temperature"]),
        max_retries=int(values["max_retries"]),
        config_path=config_path,
    )


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_user_config(config: AIConfig) -> str:
    """Render the user-level config file contents for ``config``.

    The API key is never written: it is read from an environment variable.
    """
    lines = [
        "# Archetype AI configuration (user-level).",
        "# Generated by `archetype ai setup`; safe to edit by hand.",
        "# The API key is never stored here; it is read from an environment variable.",
        f"enabled = {'true' if config.enabled else 'false'}",
    ]
    if config.base_url:
        lines.append(f"base_url = {_toml_string(config.base_url)}")
    if config.model:
        lines.append(f"model = {_toml_string(config.model)}")
    lines.extend(
        [
            f"api_key_env = {_toml_string(config.api_key_env)}",
            f"timeout_seconds = {config.timeout_seconds!r}",
            f"max_output_tokens = {config.max_output_tokens}",
            f"temperature = {config.temperature!r}",
            f"max_retries = {config.max_retries}",
        ]
    )
    return "\n".join(lines) + "\n"


def save_user_ai_config(
    config: AIConfig,
    *,
    path: Path | None = None,
) -> Path:
    """Write user-level AI settings to disk and return the path written."""
    target = path or config.config_path or user_config_path()
    target = target.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_user_config(config), encoding="utf-8")
    if os.name != "nt":
        try:
            target.chmod(0o600)
        except OSError:
            pass
    return target


def with_overrides(config: AIConfig, **overrides: object) -> AIConfig:
    """Return a copy of ``config`` with selected fields replaced."""
    clean = {key: value for key, value in overrides.items() if value is not None}
    return replace(config, **clean)

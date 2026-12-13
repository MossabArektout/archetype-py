"""Configuration loading and persistence for optional AI-assisted features.

AI support is strictly opt-in. Settings are merged in this order, with later
sources winning:

1. built-in defaults (disabled)
2. a user-level config file (``ai.toml``, never inside the repository)
3. a project-level ``[ai]`` table in ``archetype.toml`` or
   ``[tool.archetype.ai]`` in ``pyproject.toml`` (non-secret settings only)
4. ``ARCHETYPE_AI_*`` environment variables
5. explicit overrides passed by the CLI

API keys are read from the environment variable named by ``api_key_env``
(``ARCHETYPE_AI_API_KEY`` by default) or, as a fallback, from the user-level
config file. Project files can never set a key, so a key is never read from a
repository checkout.
"""

from __future__ import annotations

import json
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from archetype.ai.errors import AIConfigError

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_API_KEY_ENV = "ARCHETYPE_AI_API_KEY"
VALID_FAIL_ON = ("off", "low", "medium", "high")
VALID_PROVIDERS = ("openai-compatible",)

_ENV_PREFIX = "ARCHETYPE_AI_"


@dataclass(frozen=True)
class AIConfig:
    """Resolved AI settings for one project."""

    enabled: bool = False
    provider: str = "openai-compatible"
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    api_key: str | None = field(default=None, repr=False)
    api_key_env: str = DEFAULT_API_KEY_ENV
    api_key_source: str = "none"
    timeout_seconds: float = 60.0
    max_output_tokens: int = 1500
    temperature: float = 0.0
    max_retries: int = 2
    strict: bool = False
    fail_on: str = "high"
    max_snippet_chars: int = 16000
    max_files: int = 20
    config_path: Path | None = None

    @property
    def is_ready(self) -> bool:
        """Return whether the client has everything it needs to make a request."""
        return self.enabled and bool(self.api_key)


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


def _project_ai_table(project_root: Path) -> dict[str, object]:
    archetype_config_path = project_root / "archetype.toml"
    if archetype_config_path.is_file():
        payload = _read_toml(archetype_config_path)
        table = payload.get("ai")
        return table if isinstance(table, dict) else {}

    pyproject_path = project_root / "pyproject.toml"
    if not pyproject_path.is_file():
        return {}
    payload = _read_toml(pyproject_path)
    tool = payload.get("tool")
    if not isinstance(tool, dict):
        return {}
    archetype = tool.get("archetype")
    if not isinstance(archetype, dict):
        return {}
    table = archetype.get("ai")
    return table if isinstance(table, dict) else {}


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
    allow_secret: bool,
) -> None:
    if "enabled" in table:
        values["enabled"] = _as_bool(table["enabled"], field_name="enabled", source=source)
    if "provider" in table:
        provider = _as_str(table["provider"], field_name="provider", source=source)
        if provider not in VALID_PROVIDERS:
            raise AIConfigError(
                f"Invalid {source} 'provider': expected one of "
                f"{', '.join(VALID_PROVIDERS)}."
            )
        values["provider"] = provider
    if "base_url" in table:
        values["base_url"] = _as_str(table["base_url"], field_name="base_url", source=source)
    if "model" in table:
        values["model"] = _as_str(table["model"], field_name="model", source=source)
    if "api_key_env" in table:
        values["api_key_env"] = _as_str(
            table["api_key_env"], field_name="api_key_env", source=source
        )
    if allow_secret and "api_key" in table:
        raw_key = table["api_key"]
        if raw_key is not None and not isinstance(raw_key, str):
            raise AIConfigError(
                f"Invalid {source} 'api_key': expected a string."
            )
        if isinstance(raw_key, str) and raw_key.strip():
            values["api_key"] = raw_key.strip()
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
    if "strict" in table:
        values["strict"] = _as_bool(table["strict"], field_name="strict", source=source)
    if "fail_on" in table:
        fail_on = _as_str(table["fail_on"], field_name="fail_on", source=source)
        if fail_on not in VALID_FAIL_ON:
            raise AIConfigError(
                f"Invalid {source} 'fail_on': expected one of "
                f"{', '.join(VALID_FAIL_ON)}."
            )
        values["fail_on"] = fail_on
    if "max_snippet_chars" in table:
        values["max_snippet_chars"] = _as_int(
            table["max_snippet_chars"],
            field_name="max_snippet_chars",
            source=source,
            minimum=500,
        )
    if "max_files" in table:
        values["max_files"] = _as_int(
            table["max_files"], field_name="max_files", source=source, minimum=1
        )


def _apply_environment(values: dict[str, object]) -> None:
    mapping: dict[str, tuple[str, object]] = {
        "ENABLED": ("enabled", _as_bool),
        "PROVIDER": ("provider", _as_str),
        "BASE_URL": ("base_url", _as_str),
        "MODEL": ("model", _as_str),
        "API_KEY_ENV": ("api_key_env", _as_str),
        "TIMEOUT": ("timeout_seconds", _as_float),
        "TIMEOUT_SECONDS": ("timeout_seconds", _as_float),
        "MAX_OUTPUT_TOKENS": ("max_output_tokens", _as_int),
        "TEMPERATURE": ("temperature", _as_float),
        "MAX_RETRIES": ("max_retries", _as_int),
        "STRICT": ("strict", _as_bool),
        "FAIL_ON": ("fail_on", _as_str),
        "MAX_SNIPPET_CHARS": ("max_snippet_chars", _as_int),
        "MAX_FILES": ("max_files", _as_int),
    }

    for env_suffix, (field_name, parser) in mapping.items():
        env_name = f"{_ENV_PREFIX}{env_suffix}"
        raw = os.environ.get(env_name)
        if raw is None or not raw.strip():
            continue
        parsed = parser(raw, field_name=env_name, source="environment")
        if field_name == "provider" and parsed not in VALID_PROVIDERS:
            raise AIConfigError(
                f"Invalid environment '{env_name}': expected one of "
                f"{', '.join(VALID_PROVIDERS)}."
            )
        if field_name == "fail_on" and parsed not in VALID_FAIL_ON:
            raise AIConfigError(
                f"Invalid environment '{env_name}': expected one of "
                f"{', '.join(VALID_FAIL_ON)}."
            )
        values[field_name] = parsed


def load_ai_config(
    project_root: Path | None = None,
    *,
    overrides: Mapping[str, object] | None = None,
) -> AIConfig:
    """Load and validate the resolved AI configuration."""
    values: dict[str, object] = {
        "enabled": False,
        "provider": "openai-compatible",
        "base_url": DEFAULT_BASE_URL,
        "model": DEFAULT_MODEL,
        "api_key": None,
        "api_key_env": DEFAULT_API_KEY_ENV,
        "timeout_seconds": 60.0,
        "max_output_tokens": 1500,
        "temperature": 0.0,
        "max_retries": 2,
        "strict": False,
        "fail_on": "high",
        "max_snippet_chars": 16000,
        "max_files": 20,
    }

    config_path = user_config_path()
    if config_path.is_file():
        _apply_table(
            values,
            _read_toml(config_path),
            source=config_path.name,
            allow_secret=True,
        )

    if project_root is not None:
        project_table = _project_ai_table(project_root.resolve())
        if project_table:
            _apply_table(
                values,
                project_table,
                source="[ai] project config",
                allow_secret=False,
            )

    _apply_environment(values)

    if overrides:
        clean_overrides = {key: value for key, value in overrides.items() if value is not None}
        _apply_table(
            values,
            clean_overrides,
            source="command line",
            allow_secret=True,
        )

    api_key_env = str(values["api_key_env"])
    env_key = os.environ.get(api_key_env)
    if env_key and env_key.strip():
        api_key = env_key.strip()
        key_source = f"environment ({api_key_env})"
    else:
        configured_key = values.get("api_key")
        api_key = configured_key if isinstance(configured_key, str) and configured_key else None
        key_source = "user config" if api_key else "none"

    return AIConfig(
        enabled=bool(values["enabled"]),
        provider=str(values["provider"]),
        base_url=str(values["base_url"]),
        model=str(values["model"]),
        api_key=api_key,
        api_key_env=api_key_env,
        api_key_source=key_source,
        timeout_seconds=float(values["timeout_seconds"]),
        max_output_tokens=int(values["max_output_tokens"]),
        temperature=float(values["temperature"]),
        max_retries=int(values["max_retries"]),
        strict=bool(values["strict"]),
        fail_on=str(values["fail_on"]),
        max_snippet_chars=int(values["max_snippet_chars"]),
        max_files=int(values["max_files"]),
        config_path=config_path,
    )


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_user_config(config: AIConfig, *, api_key: str | None = None) -> str:
    """Render the user-level config file contents for ``config``."""
    key = api_key if api_key is not None else config.api_key
    lines = [
        "# Archetype AI configuration (user-level). Keep this file private.",
        "# Generated by `archetype ai setup`; safe to edit by hand.",
        f"enabled = {'true' if config.enabled else 'false'}",
        f"provider = {_toml_string(config.provider)}",
        f"base_url = {_toml_string(config.base_url)}",
        f"model = {_toml_string(config.model)}",
        f"api_key_env = {_toml_string(config.api_key_env)}",
        f"timeout_seconds = {config.timeout_seconds!r}",
        f"max_output_tokens = {config.max_output_tokens}",
        f"temperature = {config.temperature!r}",
        f"max_retries = {config.max_retries}",
        f"strict = {'true' if config.strict else 'false'}",
        f"fail_on = {_toml_string(config.fail_on)}",
        f"max_snippet_chars = {config.max_snippet_chars}",
        f"max_files = {config.max_files}",
    ]
    if key:
        lines.append(f"api_key = {_toml_string(key)}")
    return "\n".join(lines) + "\n"


def save_user_ai_config(
    config: AIConfig,
    *,
    api_key: str | None = None,
    path: Path | None = None,
) -> Path:
    """Write user-level AI settings to disk and return the path written."""
    target = path or config.config_path or user_config_path()
    target = target.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_user_config(config, api_key=api_key), encoding="utf-8")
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

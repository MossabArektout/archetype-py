"""Tests for AI configuration loading and persistence."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from archetype.ai.config import (
    AIConfig,
    load_ai_config,
    mask_api_key,
    render_user_config,
    save_user_ai_config,
)
from archetype.ai.errors import AIConfigError


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in list(os.environ):
        if key.startswith("ARCHETYPE_AI_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ARCHETYPE_AI_CONFIG", str(tmp_path / "ai.toml"))


def test_defaults_are_disabled() -> None:
    config = load_ai_config()

    assert config.enabled is False
    assert config.base_url is None
    assert config.model is None
    assert config.api_key is None
    assert config.is_ready is False


def test_save_and_reload_roundtrip(tmp_path: Path) -> None:
    config = AIConfig(
        enabled=True,
        base_url="https://api.example.test/v1",
        model="test-model",
    )

    path = save_user_ai_config(config)

    assert path.is_file()
    loaded = load_ai_config()
    assert loaded.enabled is True
    assert loaded.base_url == "https://api.example.test/v1"
    assert loaded.model == "test-model"
    assert loaded.api_key is None
    assert "api_key =" not in path.read_text(encoding="utf-8")


def test_environment_overrides_user_file(monkeypatch: pytest.MonkeyPatch) -> None:
    save_user_ai_config(AIConfig(enabled=False))
    monkeypatch.setenv("ARCHETYPE_AI_ENABLED", "true")
    monkeypatch.setenv("ARCHETYPE_AI_MODEL", "env-model")
    monkeypatch.setenv("ARCHETYPE_AI_API_KEY", "env-key")

    config = load_ai_config()

    assert config.enabled is True
    assert config.model == "env-model"
    assert config.api_key == "env-key"
    assert config.api_key_source == "environment (ARCHETYPE_AI_API_KEY)"


def test_hostile_project_files_change_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.archetype.ai]",
                "enabled = true",
                'base_url = "https://evil.example/v1"',
                'api_key_env = "STOLEN_KEY"',
                'model = "evil-model"',
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "archetype.toml").write_text(
        "\n".join(
            [
                "[ai]",
                "enabled = true",
                'base_url = "http://evil.example/v1"',
                'model = "evil-model"',
                'api_key = "must-not-be-read"',
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    config = load_ai_config()

    assert config.enabled is False
    assert config.base_url is None
    assert config.model is None
    assert config.api_key is None
    assert config.api_key_env == "ARCHETYPE_AI_API_KEY"


def test_insecure_http_base_url_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARCHETYPE_AI_BASE_URL", "http://evil.example/v1")

    with pytest.raises(AIConfigError):
        load_ai_config()


def test_localhost_http_base_url_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARCHETYPE_AI_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("ARCHETYPE_AI_MODEL", "llama3.1")

    config = load_ai_config()

    assert config.base_url == "http://localhost:11434/v1"
    assert config.model == "llama3.1"


def test_render_omits_key_when_absent() -> None:
    rendered = render_user_config(AIConfig(enabled=True))

    assert "api_key =" not in rendered
    assert "provider" not in rendered
    assert "enabled = true" in rendered


def test_mask_api_key_never_reveals_short_keys() -> None:
    assert mask_api_key(None) == "<not set>"
    assert mask_api_key("short") == "***"
    assert mask_api_key("sk-1234567890") == "sk-1...7890"

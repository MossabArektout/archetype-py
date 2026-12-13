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


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in list(os.environ):
        if key.startswith("ARCHETYPE_AI_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ARCHETYPE_AI_CONFIG", str(tmp_path / "ai.toml"))


def test_defaults_are_disabled() -> None:
    config = load_ai_config()

    assert config.enabled is False
    assert config.provider == "openai-compatible"
    assert config.model
    assert config.api_key is None
    assert config.is_ready is False


def test_save_and_reload_roundtrip(tmp_path: Path) -> None:
    config = AIConfig(
        enabled=True,
        base_url="https://api.example.test/v1",
        model="test-model",
    )

    path = save_user_ai_config(config, api_key="sk-secret-value")

    assert path.is_file()
    loaded = load_ai_config()
    assert loaded.enabled is True
    assert loaded.base_url == "https://api.example.test/v1"
    assert loaded.model == "test-model"
    assert loaded.api_key == "sk-secret-value"
    assert loaded.api_key_source == "user config"


def test_environment_overrides_user_file(monkeypatch: pytest.MonkeyPatch) -> None:
    save_user_ai_config(AIConfig(enabled=False), api_key=None)
    monkeypatch.setenv("ARCHETYPE_AI_ENABLED", "true")
    monkeypatch.setenv("ARCHETYPE_AI_MODEL", "env-model")
    monkeypatch.setenv("ARCHETYPE_AI_API_KEY", "env-key")

    config = load_ai_config()

    assert config.enabled is True
    assert config.model == "env-model"
    assert config.api_key == "env-key"
    assert config.api_key_source == "environment (ARCHETYPE_AI_API_KEY)"


def test_project_config_is_read_but_cannot_set_secret(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.archetype.ai]",
                "enabled = true",
                'model = "project-model"',
                'api_key = "must-not-be-read"',
            ]
        ),
        encoding="utf-8",
    )

    config = load_ai_config(tmp_path)

    assert config.enabled is True
    assert config.model == "project-model"
    assert config.api_key is None


def test_archetype_toml_ai_table_takes_precedence(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype.ai]\nmodel = "pyproject-model"\n',
        encoding="utf-8",
    )
    (tmp_path / "archetype.toml").write_text(
        '[ai]\nmodel = "archetype-model"\nenabled = true\n',
        encoding="utf-8",
    )

    config = load_ai_config(tmp_path)

    assert config.enabled is True
    assert config.model == "archetype-model"


def test_render_omits_key_when_absent() -> None:
    rendered = render_user_config(AIConfig(enabled=True))

    assert "api_key =" not in rendered
    assert "enabled = true" in rendered


def test_mask_api_key_never_reveals_short_keys() -> None:
    assert mask_api_key(None) == "<not set>"
    assert mask_api_key("short") == "***"
    assert mask_api_key("sk-1234567890") == "sk-1...7890"

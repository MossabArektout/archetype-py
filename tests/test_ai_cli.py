"""Tests for the `archetype ai` CLI surface."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.ai import commands as ai_commands
from archetype.ai.config import load_ai_config
from archetype.ai.review import Finding, ReviewContext, ReviewReport
from archetype.check import cli


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in list(os.environ):
        if key.startswith("ARCHETYPE_AI_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("ARCHETYPE_AI_CONFIG", str(tmp_path / "ai.toml"))


def test_ai_help_lists_commands() -> None:
    result = CliRunner().invoke(cli, ["ai", "--help"])

    assert result.exit_code == 0
    assert "setup" in result.output
    assert "review" in result.output
    assert "interview" in result.output


def test_setup_show_reports_disabled_config() -> None:
    result = CliRunner().invoke(cli, ["ai", "setup", ".", "--show"])

    assert result.exit_code == 0
    assert "Enabled: False" in result.output
    assert "API key: <not set>" in result.output


def test_setup_non_interactive_persists_settings() -> None:
    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "setup",
            ".",
            "--non-interactive",
            "--api-key",
            "sk-test-value",
            "--base-url",
            "https://api.example.test/v1",
            "--model",
            "test-model",
            "--strict",
        ],
    )

    assert result.exit_code == 0
    config = load_ai_config(Path("."))
    assert config.enabled is True
    assert config.model == "test-model"
    assert config.api_key == "sk-test-value"
    assert config.strict is True


def test_review_refuses_when_disabled() -> None:
    result = CliRunner().invoke(cli, ["ai", "review", ".", "--file", "archetype/__init__.py"])

    assert result.exit_code == 1
    assert "disabled" in result.output.lower()


def test_review_prints_findings_and_strict_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ARCHETYPE_AI_ENABLED", "true")
    monkeypatch.setenv("ARCHETYPE_AI_API_KEY", "sk-test")
    context = ReviewContext(
        project_root=Path("."),
        scope="pkg",
        standards="",
        graph_facts="",
        code_blocks="",
        targets=["pkg/api.py"],
    )
    report = ReviewReport(
        summary="One concern.",
        findings=[Finding(severity="high", summary="API imports DB", file="pkg/api.py", line=7)],
    )
    monkeypatch.setattr(ai_commands, "build_review_context", lambda *args, **kwargs: context)
    monkeypatch.setattr(ai_commands, "run_review", lambda *args, **kwargs: report)

    advisory = CliRunner().invoke(cli, ["ai", "review", ".", "--file", "archetype/__init__.py"])
    strict = CliRunner().invoke(
        cli,
        ["ai", "review", ".", "--file", "archetype/__init__.py", "--strict", "--fail-on", "high"],
    )
    structured = CliRunner().invoke(
        cli,
        ["ai", "review", ".", "--file", "archetype/__init__.py", "--json"],
    )

    assert advisory.exit_code == 0
    assert "API imports DB" in advisory.output
    assert strict.exit_code == 1
    payload = json.loads(structured.output)
    assert payload["findings"][0]["severity"] == "high"
    assert payload["model"]


def test_interview_template_mentions_questions() -> None:
    result = CliRunner().invoke(cli, ["ai", "interview", ".", "--template"])

    assert result.exit_code == 0
    assert "no_cycles" in result.output
    assert "forbidden" in result.output


def test_interview_dry_run_prints_valid_python(tmp_path: Path) -> None:
    answers = tmp_path / "answers.toml"
    answers.write_text(
        "\n".join(
            [
                "no_cycles = true",
                'layers = ["pkg.api", "pkg.db"]',
                'forbidden = ["pkg.api -> pkg.db"]',
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["ai", "interview", ".", "--answers", str(answers), "--dry-run"],
    )

    assert result.exit_code == 0
    ast.parse(result.output)
    assert "no_cycles" in result.output


def test_interview_writes_validated_architecture(tmp_path: Path) -> None:
    project = tmp_path / "project"
    package = project / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("VALUE = 1\n", encoding="utf-8")

    answers = tmp_path / "answers.toml"
    answers.write_text("no_cycles = true\n", encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        ["ai", "interview", str(project), "--answers", str(answers)],
    )

    assert result.exit_code == 0, result.output
    generated = project / "architecture.py"
    assert generated.is_file()
    assert "no_cycles" in generated.read_text(encoding="utf-8")

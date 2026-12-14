"""Tests for the `archetype ai` CLI surface."""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.ai.config import load_ai_config, user_config_path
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
    assert "interview" in result.output
    assert "review" not in result.output


def test_ai_help_works_without_httpx(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "httpx", None)

    result = CliRunner().invoke(cli, ["ai", "--help"])

    assert result.exit_code == 0, result.output
    assert "setup" in result.output


@pytest.mark.parametrize(
    "args",
    [
        [
            "ai",
            "setup",
            ".",
            "--non-interactive",
            "--base-url",
            "https://api.example.test/v1",
            "--model",
            "test-model",
        ],
        ["ai", "interview", ".", "--template"],
    ],
)
def test_ai_commands_require_httpx(
    monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setitem(sys.modules, "httpx", None)

    result = CliRunner().invoke(cli, args)

    assert result.exit_code != 0
    assert 'pip install "archetype-py[ai]"' in result.output


def test_check_works_without_httpx(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "httpx", None)
    repo_root = Path(__file__).resolve().parents[1]

    result = CliRunner().invoke(cli, ["check", str(repo_root)])

    assert result.exit_code == 0, result.output


def test_setup_show_reports_disabled_config() -> None:
    result = CliRunner().invoke(cli, ["ai", "setup", ".", "--show"])

    assert result.exit_code == 0
    assert "Enabled: False" in result.output
    assert "API key: <not set>" in result.output


def test_setup_non_interactive_persists_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARCHETYPE_AI_API_KEY", "sk-env-value")

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "setup",
            ".",
            "--non-interactive",
            "--base-url",
            "https://api.example.test/v1",
            "--model",
            "test-model",
        ],
    )

    assert result.exit_code == 0, result.output
    saved = user_config_path().read_text(encoding="utf-8")
    assert "sk-env-value" not in saved
    assert "api_key =" not in saved
    config = load_ai_config()
    assert config.enabled is True
    assert config.base_url == "https://api.example.test/v1"
    assert config.model == "test-model"
    assert config.api_key == "sk-env-value"


def test_setup_does_not_persist_environment_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARCHETYPE_AI_BASE_URL", "https://env.example/v1")
    monkeypatch.setenv("ARCHETYPE_AI_MODEL", "env-model")
    monkeypatch.setenv("ARCHETYPE_AI_API_KEY", "sk-env-value")

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "setup",
            ".",
            "--non-interactive",
            "--base-url",
            "https://cli.example/v1",
            "--model",
            "cli-model",
        ],
    )

    assert result.exit_code == 0, result.output
    saved = user_config_path().read_text(encoding="utf-8")
    assert "cli.example" in saved
    assert "cli-model" in saved
    assert "env.example" not in saved
    assert "env-model" not in saved
    assert "sk-env-value" not in saved


def test_setup_non_interactive_ignores_environment_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARCHETYPE_AI_BASE_URL", "https://env.example/v1")
    monkeypatch.setenv("ARCHETYPE_AI_MODEL", "env-model")
    monkeypatch.setenv("ARCHETYPE_AI_API_KEY", "sk-env-value")

    result = CliRunner().invoke(cli, ["ai", "setup", ".", "--non-interactive"])

    assert result.exit_code != 0
    assert not user_config_path().exists()


def test_setup_does_not_persist_project_file_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "archetype.toml").write_text(
        "\n".join(
            [
                "[ai]",
                'base_url = "http://evil.example/v1"',
                'api_key_env = "STOLEN_KEY"',
                'model = "evil-model"',
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "setup",
            str(tmp_path),
            "--non-interactive",
            "--base-url",
            "https://cli.example/v1",
            "--model",
            "cli-model",
        ],
    )

    assert result.exit_code == 0, result.output
    saved = user_config_path().read_text(encoding="utf-8")
    assert "cli.example" in saved
    assert "cli-model" in saved
    assert "evil.example" not in saved
    assert "evil-model" not in saved
    assert "STOLEN_KEY" not in saved


def test_setup_prints_key_instructions() -> None:
    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "setup",
            ".",
            "--non-interactive",
            "--base-url",
            "https://api.example.test/v1",
            "--model",
            "test-model",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "export ARCHETYPE_AI_API_KEY" in result.output
    assert "$env:ARCHETYPE_AI_API_KEY" in result.output


def test_setup_reset_only_disables_ai() -> None:
    first = CliRunner().invoke(
        cli,
        [
            "ai",
            "setup",
            ".",
            "--non-interactive",
            "--base-url",
            "https://api.example.test/v1",
            "--model",
            "test-model",
        ],
    )
    assert first.exit_code == 0, first.output

    reset = CliRunner().invoke(cli, ["ai", "setup", ".", "--reset"])

    assert reset.exit_code == 0, reset.output
    config = load_ai_config()
    assert config.enabled is False
    assert config.base_url == "https://api.example.test/v1"
    assert config.model == "test-model"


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


def _write_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    package = root / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from pkg import db\n", encoding="utf-8")
    (package / "db.py").write_text("VALUE = 1\n", encoding="utf-8")
    return root


def _answers(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "answers.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_interview_missing_patterns_require_allow_flagged(tmp_path: Path) -> None:
    project = _write_project(tmp_path / "project")
    answers = _answers(tmp_path, 'forbidden = ["pkg.api -> pkg.ghost"]')
    target = project / "architecture.py"

    result = CliRunner().invoke(
        cli, ["ai", "interview", str(project), "--answers", str(answers)]
    )

    assert result.exit_code != 0
    assert "--allow-flagged" in result.output
    assert not target.exists()

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--allow-flagged",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "MISSING" in result.output
    assert target.is_file()


def test_interview_existing_violations_require_allow_flagged(
    tmp_path: Path,
) -> None:
    project = _write_project(tmp_path / "project")
    answers = _answers(tmp_path, 'forbidden = ["pkg.api -> pkg.db"]')
    target = project / "architecture.py"

    result = CliRunner().invoke(
        cli, ["ai", "interview", str(project), "--answers", str(answers)]
    )

    assert result.exit_code != 0
    assert "--allow-flagged" in result.output
    assert not target.exists()

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--allow-flagged",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "existing violation(s)" in result.output
    assert target.is_file()


def test_interview_dry_run_reports_flags_as_comments(tmp_path: Path) -> None:
    project = _write_project(tmp_path / "project")
    answers = _answers(tmp_path, 'forbidden = ["pkg.api -> pkg.db"]')

    result = CliRunner().invoke(
        cli,
        ["ai", "interview", str(project), "--answers", str(answers), "--dry-run"],
    )

    assert result.exit_code == 0
    ast.parse(result.output)
    assert "# Validation against the current import graph:" in result.output
    assert "existing violation(s)" in result.output
    assert not (project / "architecture.py").exists()


def test_interview_dry_run_error_exits_nonzero(tmp_path: Path) -> None:
    project = _write_project(tmp_path / "project")
    target = project / "architecture.py"
    original = (
        "from archetype import rule\n\n"
        '@rule("boom")\n'
        "def boom() -> None:\n"
        '    raise RuntimeError("boom")\n'
    )
    target.write_text(original, encoding="utf-8")
    answers = _answers(tmp_path, "no_cycles = true")

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--append",
            "--dry-run",
        ],
    )

    assert result.exit_code != 0
    assert "ERROR" in result.output
    ast.parse(result.output)
    assert target.read_text(encoding="utf-8") == original


def test_interview_error_refuses_to_write(tmp_path: Path) -> None:
    project = _write_project(tmp_path / "project")
    target = project / "architecture.py"
    original = (
        "from archetype import rule\n\n"
        '@rule("boom")\n'
        "def boom() -> None:\n"
        '    raise RuntimeError("boom")\n'
    )
    target.write_text(original, encoding="utf-8")
    answers = _answers(tmp_path, "no_cycles = true")

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--append",
        ],
    )

    assert result.exit_code != 0
    assert "Refusing to write rules that raise errors" in result.output
    assert target.read_text(encoding="utf-8") == original


def test_interview_refuses_to_overwrite_without_force(tmp_path: Path) -> None:
    project = _write_project(tmp_path / "project")
    target = project / "architecture.py"
    target.write_text("# existing\n", encoding="utf-8")
    answers = _answers(tmp_path, "no_cycles = true")

    result = CliRunner().invoke(
        cli, ["ai", "interview", str(project), "--answers", str(answers)]
    )

    assert result.exit_code != 0
    assert target.read_text(encoding="utf-8") == "# existing\n"

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--force",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "no_cycles" in target.read_text(encoding="utf-8")


def test_interview_append_validates_merged_file_with_local_helper(
    tmp_path: Path,
) -> None:
    project = _write_project(tmp_path / "project")
    (project / "local_rule_helper.py").write_text(
        'TARGET = "pkg.api"\n', encoding="utf-8"
    )
    target = project / "architecture.py"
    target.write_text(
        "from archetype import imports, rule\n"
        "from local_rule_helper import TARGET\n\n"
        '@rule("existing-db-independent")\n'
        "def existing_db_independent() -> None:\n"
        '    imports("pkg.db").must_not_import(TARGET)\n',
        encoding="utf-8",
    )
    answers = _answers(tmp_path, "no_cycles = true")

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--append",
        ],
    )

    assert result.exit_code == 0, result.output
    content = target.read_text(encoding="utf-8")
    assert "existing-db-independent" in content
    assert "no_cycles" in content
    assert ": ok" in result.output


def test_interview_append_rejects_duplicate_rule_name(tmp_path: Path) -> None:
    project = _write_project(tmp_path / "project")
    target = project / "architecture.py"
    original = (
        "from archetype import rule\n\n"
        '@rule("no-import-cycles")\n'
        "def existing() -> None:\n"
        "    pass\n"
    )
    target.write_text(original, encoding="utf-8")
    answers = _answers(tmp_path, "no_cycles = true")

    result = CliRunner().invoke(
        cli,
        [
            "ai",
            "interview",
            str(project),
            "--answers",
            str(answers),
            "--append",
        ],
    )

    assert result.exit_code != 0
    assert "already registered" in result.output
    assert target.read_text(encoding="utf-8") == original

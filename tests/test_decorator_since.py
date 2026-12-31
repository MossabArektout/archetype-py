"""Tests for the @since decorator and git date utilities."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.analysis.git_utils import (
    get_file_last_modified_date,
    get_files_modified_after,
    parse_date_string,
)
from archetype.analysis.models import RuleResult, Violation
from archetype.check import cli
from archetype.dsl import query as query_module
from archetype.rule import escalate, registry, rule, since, warn

rule_module = importlib.import_module("archetype.rule")


@pytest.fixture(autouse=True)
def clear_registry() -> None:
    registry.clear()
    yield
    registry.clear()


@pytest.fixture(autouse=True)
def restore_current_root() -> None:
    original_root = query_module._current_root
    yield
    query_module._current_root = original_root


def test_since_passes_when_all_violations_are_before_since_date(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query_module._current_root = tmp_path
    old_file = (tmp_path / "old.py").resolve()
    old_file.write_text("print('old')\n", encoding="utf-8")

    monkeypatch.setattr(
        rule_module,
        "get_files_modified_after",
        lambda *_args, **_kwargs: set(),
    )

    violations = [
        Violation(
            module="app.api",
            file=old_file,
            line=1,
            message="must not import db",
        )
    ]

    @rule("old-violations-only")
    @since("2026-01-01")
    def scoped_rule() -> None:
        exc = AssertionError("rule failed")
        setattr(exc, "violations", violations)
        raise exc

    results = registry.run_all()

    assert len(results) == 1
    assert results[0].passed is True
    assert results[0].violations == []
    assert results[0].filtered_violations == violations


def test_since_fails_with_only_violations_in_recent_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query_module._current_root = tmp_path
    recent_file = (tmp_path / "recent.py").resolve()
    old_file = (tmp_path / "old.py").resolve()
    recent_file.write_text("print('recent')\n", encoding="utf-8")
    old_file.write_text("print('old')\n", encoding="utf-8")

    monkeypatch.setattr(
        rule_module,
        "get_files_modified_after",
        lambda *_args, **_kwargs: {recent_file},
    )

    recent_violation = Violation(
        module="app.api",
        file=recent_file,
        line=2,
        message="recent violation",
    )
    old_violation = Violation(
        module="app.api",
        file=old_file,
        line=1,
        message="old violation",
    )

    @rule("mixed-violations")
    @since("2026-01-01")
    def scoped_rule() -> None:
        exc = AssertionError("rule failed")
        setattr(exc, "violations", [recent_violation, old_violation])
        raise exc

    results = registry.run_all()

    assert len(results) == 1
    assert results[0].passed is False
    assert results[0].violations == [recent_violation]
    assert results[0].filtered_violations == [old_violation]


def test_since_date_is_stored_in_rule_result() -> None:
    @rule("scoped-pass")
    @since("2026-01-01")
    def scoped_pass() -> None:
        return None

    results = registry.run_all()

    assert len(results) == 1
    assert results[0].passed is True
    assert results[0].since_date == "2026-01-01"


def test_parse_date_string_invalid_format_raises_clear_error() -> None:
    with pytest.raises(ValueError, match=r"Expected format: YYYY-MM-DD"):
        parse_date_string("01-01-2026")


def test_parse_date_string_rejects_non_ascii_digits() -> None:
    with pytest.raises(ValueError, match=r"Expected format: YYYY-MM-DD"):
        parse_date_string("000١-01-01")


def test_get_file_last_modified_date_falls_back_to_filesystem_time_when_git_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_file = tmp_path / "module.py"
    test_file.write_text("print('hello')\n", encoding="utf-8")

    fallback_dt = datetime(2025, 6, 15, 12, 30, 0)
    os.utime(test_file, (fallback_dt.timestamp(), fallback_dt.timestamp()))

    def raise_git_missing(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise FileNotFoundError("git not found")

    monkeypatch.setattr("archetype.analysis.git_utils.subprocess.run", raise_git_missing)

    last_modified = get_file_last_modified_date(test_file, tmp_path)

    assert last_modified == date(2025, 6, 15)


def test_passing_rule_still_passes_with_since_applied() -> None:
    @rule("always-pass")
    @since("2099-01-01")
    def always_pass() -> None:
        return None

    results = registry.run_all()

    assert len(results) == 1
    assert results[0].passed is True
    assert results[0].violations == []
    assert results[0].since_date == "2099-01-01"


_needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
_OLD_DATE = "2020-01-01T12:00:00"


def _git(repo: Path, *args: str, when: str | None = None) -> None:
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when} if when else None
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)


def _old_repo(root: Path) -> Path:
    """A project whose files were all last committed on 2020-01-01."""
    files = {
        "architecture.py": (
            "from archetype import imports, rule, since\n"
            "\n"
            "@rule('db-must-not-import-api')\n"
            "@since('2021-01-01')\n"
            "def db_must_not_import_api() -> None:\n"
            "    imports('myapp.db').must_not_import('myapp.api')\n"
        ),
        "myapp/__init__.py": "",
        "myapp/api/__init__.py": "",
        "myapp/api/views.py": "",
        "myapp/db/__init__.py": "",
        "myapp/db/models.py": "",
    }
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "config", "core.autocrlf", "false")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "old", when=_OLD_DATE)
    return root


@_needs_git
@pytest.mark.parametrize("staged", [False, True])
def test_uncommitted_edit_to_an_old_file_counts_as_modified_today(
    tmp_path: Path, staged: bool
) -> None:
    repo = _old_repo(tmp_path)
    models = repo / "myapp" / "db" / "models.py"
    models.write_text("from myapp.api import views\n", encoding="utf-8")
    if staged:
        _git(repo, "add", "myapp/db/models.py")

    assert get_files_modified_after("2021-01-01", repo) == {models.resolve()}


@_needs_git
def test_since_rule_fails_on_an_uncommitted_violation_in_an_old_file(tmp_path: Path) -> None:
    """Regression: a pre-commit hook passed a new violation in an old file."""
    repo = _old_repo(tmp_path)
    (repo / "myapp" / "db" / "models.py").write_text(
        "from myapp.api import views\n", encoding="utf-8"
    )
    _git(repo, "add", "myapp/db/models.py")

    result = CliRunner().invoke(cli, ["check", str(repo), "--no-cache"])

    assert result.exit_code == 1, result.output
    assert "myapp/db/models.py:1" in result.output

    # Once committed before the date, it is an old violation again.
    _git(repo, "commit", "-q", "-m", "old violation", when=_OLD_DATE)
    result = CliRunner().invoke(cli, ["check", str(repo), "--no-cache"])

    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("severity", ["warn", "escalate"])
@pytest.mark.parametrize("since_outermost", [False, True])
@pytest.mark.parametrize("mixed", [False, True])
def test_since_and_warning_decorators_compose(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    severity: str,
    since_outermost: bool,
    mixed: bool,
) -> None:
    query_module._current_root = tmp_path
    recent_file = (tmp_path / "recent.py").resolve()
    old_file = (tmp_path / "old.py").resolve()
    monkeypatch.setattr(
        rule_module,
        "get_files_modified_after",
        lambda *_args, **_kwargs: {recent_file},
    )
    monkeypatch.setattr(rule_module, "_today", lambda: date(2026, 1, 1))
    old = Violation(module="old", file=old_file, line=1, message="old")
    recent = Violation(module="recent", file=recent_file, line=1, message="recent")

    def fails() -> None:
        exc = AssertionError("rule failed")
        setattr(exc, "violations", [old, recent] if mixed else [old])
        raise exc

    severity_decorator = warn if severity == "warn" else escalate("2026-02-01")
    since_decorator = since("2025-01-01")
    decorated = (
        since_decorator(severity_decorator(fails))
        if since_outermost
        else severity_decorator(since_decorator(fails))
    )
    rule("scoped-warning")(decorated)
    [result] = registry.run_all()

    assert result.passed is not mixed
    assert result.warned is mixed
    assert result.violations == ([recent] if mixed else [])
    assert result.filtered_violations == [old]
    assert result.since_date == "2025-01-01"
    if severity == "escalate":
        assert result.escalate_date == "2026-02-01"


@_needs_git
@pytest.mark.parametrize("severity", ["@warn", '@escalate(warn_until="2099-01-01")'])
@pytest.mark.parametrize("since_outermost", [False, True])
def test_cli_since_and_warning_decorators_filter_old_violations(
    tmp_path: Path, severity: str, since_outermost: bool
) -> None:
    repo = _old_repo(tmp_path)
    decorators = ['@since("2021-01-01")', severity]
    if not since_outermost:
        decorators.reverse()
    (repo / "architecture.py").write_text(
        "from archetype import imports, rule, since, warn, escalate\n"
        "@rule('db-must-not-import-api')\n"
        + "\n".join(decorators)
        + "\ndef db_must_not_import_api() -> None:\n"
        "    imports('myapp.db').must_not_import('myapp.api')\n",
        encoding="utf-8",
    )
    models = repo / "myapp" / "db" / "models.py"
    models.write_text("from myapp.api import views\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "old violation", when=_OLD_DATE)

    result = CliRunner().invoke(cli, ["check", str(repo), "--no-cache"])
    assert result.exit_code == 0, result.output
    assert "myapp/db/models.py:1" not in result.output

    # An edit to that file after the date makes the warning visible again.
    models.write_text("from myapp.api import views\n# edited\n", encoding="utf-8")
    result = CliRunner().invoke(cli, ["check", str(repo), "--no-cache"])
    assert result.exit_code == 0, result.output
    assert "myapp/db/models.py:1" in result.output


@_needs_git
def test_warn_outside_since_returned_failure_is_nonblocking(tmp_path: Path) -> None:
    repo = _old_repo(tmp_path)
    (repo / "architecture.py").write_text(
        "from pathlib import Path\n"
        "from archetype import rule, since, warn\n"
        "from archetype.analysis.models import RuleResult, Violation\n"
        "@rule('registered-warning')\n"
        "@warn\n"
        "@since('2021-01-01')\n"
        "def returned_failure():\n"
        "    violation = Violation(module='myapp.db.models', file=Path('myapp/db/models.py'), "
        "line=1, message='new violation')\n"
        "    return RuleResult(name='function-name', passed=False, violations=[violation])\n",
        encoding="utf-8",
    )
    models = repo / "myapp" / "db" / "models.py"
    models.write_text("# changed\n", encoding="utf-8")
    result = CliRunner().invoke(cli, ["check", str(repo), "--no-cache", "--format", "json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["summary"]["warned"] == 1
    assert payload["rules"][0]["name"] == "registered-warning"
    assert payload["rules"][0]["status"] == "warned"


def test_warn_outside_since_filtered_result_keeps_registered_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    query_module._current_root = tmp_path
    old = Violation(module="old", file=tmp_path / "old.py", line=1, message="old")
    monkeypatch.setattr(rule_module, "get_files_modified_after", lambda *_args, **_kwargs: set())

    @rule("registered-warning")
    @warn
    @since("2025-01-01")
    def function_name() -> RuleResult:
        return RuleResult(name="function-name", passed=False, violations=[old])

    # Check the decorator result itself, before the registry normalizes its name.
    outcome = function_name()
    assert isinstance(outcome, RuleResult)
    assert outcome.name == "registered-warning"
    assert outcome.passed is True
    assert outcome.warned is False
    assert outcome.is_warning is True
    assert outcome.violations == []
    assert outcome.filtered_violations == [old]
    assert outcome.since_date == "2025-01-01"

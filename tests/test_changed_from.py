"""Tests for --changed-from against real Git repositories (#198)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.analysis.git_utils import get_files_changed_from
from archetype.check import cli

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with an app/ project and a root-level tool, on branch feat."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "config", "core.autocrlf", "false")
    _write(root / ".gitignore", "ignored.py\n")
    _write(root / "tool.py", "x = 1\n")
    _write(root / "app" / "pkg" / "a.py", "x = 1\n")
    _write(root / "app" / "pkg" / "b.py", "x = 1\n")
    _write(root / "app" / "pkg" / "c.py", "x = 1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "checkout", "-q", "-b", "feat")
    return root


def _rel(paths: set[Path], root: Path) -> set[str]:
    return {p.relative_to(root.resolve()).as_posix() for p in paths}


def test_committed_changes_on_branch(repo: Path) -> None:
    _write(repo / "app" / "pkg" / "a.py", "x = 2\n")
    _git(repo, "commit", "-q", "-am", "change a")

    assert _rel(get_files_changed_from("main", repo), repo) == {"app/pkg/a.py"}


def test_changes_on_ref_after_branching_are_not_reported(repo: Path) -> None:
    _git(repo, "checkout", "-q", "main")
    _write(repo / "app" / "pkg" / "c.py", "x = 2\n")
    _git(repo, "commit", "-q", "-am", "change c on main")
    _git(repo, "checkout", "-q", "feat")

    assert get_files_changed_from("main", repo) == set()


def test_uncommitted_and_untracked_changes(repo: Path) -> None:
    _write(repo / "app" / "pkg" / "a.py", "x = 2\n")  # unstaged
    _write(repo / "app" / "pkg" / "b.py", "x = 2\n")
    _git(repo, "add", "app/pkg/b.py")  # staged
    _write(repo / "app" / "pkg" / "new.py", "x = 1\n")  # untracked
    _write(repo / "app" / "pkg" / "ignored.py", "x = 1\n")  # ignored
    _write(repo / "app" / "pkg" / "notes.txt", "not python\n")

    assert _rel(get_files_changed_from("main", repo), repo) == {
        "app/pkg/a.py",
        "app/pkg/b.py",
        "app/pkg/new.py",
    }


def test_deleted_files_are_not_reported(repo: Path) -> None:
    _git(repo, "rm", "-q", "app/pkg/a.py")
    (repo / "app" / "pkg" / "b.py").unlink()

    assert get_files_changed_from("main", repo) == set()


def test_project_in_subdirectory(repo: Path) -> None:
    project = repo / "app"
    _write(project / "pkg" / "a.py", "x = 2\n")
    _git(repo, "commit", "-q", "-am", "change a")
    _write(project / "pkg" / "b.py", "x = 2\n")
    _write(project / "pkg" / "new.py", "x = 1\n")
    # Changes outside the project are left out.
    _write(repo / "tool.py", "x = 2\n")
    _write(repo / "other.py", "x = 1\n")

    assert _rel(get_files_changed_from("main", project), project) == {
        "pkg/a.py",
        "pkg/b.py",
        "pkg/new.py",
    }


def test_exclude_patterns_apply(repo: Path) -> None:
    _write(repo / "app" / "pkg" / "a.py", "x = 2\n")
    _write(repo / "app" / "pkg" / "b.py", "x = 2\n")

    changed = get_files_changed_from("main", repo / "app", exclude_patterns=["pkg/b.py"])

    assert _rel(changed, repo / "app") == {"pkg/a.py"}


def test_unknown_ref_raises(repo: Path) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        get_files_changed_from("no-such-ref", repo)


def test_cli_reports_uncommitted_violation_in_subdirectory_project(repo: Path) -> None:
    project = repo / "backend"
    _write(project / "shop" / "__init__.py", "")
    _write(project / "shop" / "api.py", "x = 1\n")
    _write(project / "shop" / "db.py", "x = 1\n")
    _write(
        project / "architecture.py",
        "from archetype import imports, rule\n"
        "\n"
        "@rule('api-must-not-import-db')\n"
        "def _api_not_db() -> None:\n"
        "    imports('shop.api').must_not_import('shop.db')\n",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "add backend")
    _git(repo, "checkout", "-q", "-b", "work")
    # Uncommitted change, in a project that isn't at the repository root.
    _write(project / "shop" / "api.py", "from shop import db\n")

    result = CliRunner().invoke(cli, ["check", str(project), "--changed-from", "feat"])

    assert result.exit_code == 1, result.output
    assert "(1 changed Python files)" in result.output
    assert "api-must-not-import-db" in result.output


def _write_checked_project(root: Path) -> None:
    _write(root / "shop" / "__init__.py", "")
    _write(
        root / "architecture.py",
        "from archetype import rule\n\n@rule('noop')\ndef _noop() -> None:\n    pass\n",
    )


def test_cli_changed_from_outside_a_repository_says_so(tmp_path: Path) -> None:
    _write_checked_project(tmp_path)

    result = CliRunner().invoke(cli, ["check", str(tmp_path), "--changed-from", "main"])

    assert result.exit_code == 1
    assert "Error: --changed-from 'main' failed: fatal: not a git repository" in result.output
    assert "Run archetype inside a git repository, or leave out --changed-from." in result.output
    assert "exit status" not in result.output


def test_cli_changed_from_unknown_ref_shows_git_message_and_fetch_hint(repo: Path) -> None:
    _write_checked_project(repo / "app")

    result = CliRunner().invoke(
        cli, ["check", str(repo / "app"), "--changed-from", "origin/main"]
    )

    assert result.exit_code == 1
    assert "Error: --changed-from 'origin/main' failed: fatal: Not a valid object name" in (
        result.output
    )
    assert "git fetch origin main" in result.output
    assert "fetch-depth: 0" in result.output
    assert "exit status" not in result.output


def test_cli_changed_from_in_a_shallow_clone_explains_the_missing_history(
    repo: Path, tmp_path: Path
) -> None:
    """Regression: git prints nothing here, so the error was only an exit status."""
    _git(repo, "checkout", "-q", "main")
    _write(repo / "tool.py", "x = 2\n")
    _git(repo, "commit", "-q", "-am", "main moves on")
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", "--no-single-branch", repo.as_uri(), str(clone)],
        check=True,
        capture_output=True,
    )
    _git(clone, "checkout", "-q", "feat")
    _write_checked_project(clone / "app")

    result = CliRunner().invoke(
        cli, ["check", str(clone / "app"), "--changed-from", "origin/main"]
    )

    assert result.exit_code == 1
    assert "'origin/main' and HEAD have no commit in common in this clone" in result.output
    assert "fetch-depth: 0" in result.output
    assert "exit status" not in result.output


def test_cli_changed_from_reports_fan_in_violation_when_importer_changes(repo: Path) -> None:
    project = repo / "fanin"
    _write(project / "myapp" / "__init__.py", "")
    _write(project / "myapp" / "core.py", "")
    _write(project / "myapp" / "a.py", "import myapp.core\n")
    _write(project / "myapp" / "b.py", "")
    _write(project / "myapp" / "other.py", "x = 1\n")
    _write(
        project / "architecture.py",
        "from archetype import imports, rule\n"
        "\n"
        "@rule('core-fan-in')\n"
        "def core_fan_in() -> None:\n"
        "    imports('myapp.core').fan_in_at_most(1)\n",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "add fanin project")

    _write(project / "myapp" / "b.py", "import myapp.core\n")
    result = CliRunner().invoke(cli, ["check", str(project), "--changed-from", "HEAD"])

    assert result.exit_code == 1, result.output
    assert "core-fan-in" in result.output


def test_cli_changed_from_skips_fan_in_violation_when_neither_target_nor_importers_change(
    repo: Path,
) -> None:
    project = repo / "fanin"
    _write(project / "myapp" / "__init__.py", "")
    _write(project / "myapp" / "core.py", "")
    _write(project / "myapp" / "a.py", "import myapp.core\n")
    _write(project / "myapp" / "b.py", "import myapp.core\n")
    _write(project / "myapp" / "other.py", "x = 1\n")
    _write(
        project / "architecture.py",
        "from archetype import imports, rule\n"
        "\n"
        "@rule('core-fan-in')\n"
        "def core_fan_in() -> None:\n"
        "    imports('myapp.core').fan_in_at_most(1)\n",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "add fanin project with pre-existing violation")

    _write(project / "myapp" / "other.py", "x = 2\n")
    result = CliRunner().invoke(cli, ["check", str(project), "--changed-from", "HEAD"])

    assert result.exit_code == 0, result.output
    assert "Fan-in violation" not in result.output
    assert "1 passed, 0 failed" in result.output

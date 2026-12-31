"""Finding the repository root without asking git."""

from __future__ import annotations

from pathlib import Path

import pytest

from archetype.analysis.git_utils import get_repository_root


def _make_repository(root: Path) -> None:
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


def test_repository_root_is_found_from_a_nested_project(tmp_path: Path) -> None:
    _make_repository(tmp_path)
    project = tmp_path / "services" / "backend"
    project.mkdir(parents=True)

    assert get_repository_root(project) == tmp_path.resolve()
    assert get_repository_root(tmp_path) == tmp_path.resolve()


def test_linked_worktrees_and_submodules_are_their_own_root(tmp_path: Path) -> None:
    _make_repository(tmp_path)
    worktree = tmp_path / "vendor" / "library"
    project = worktree / "backend"
    project.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: ../../.git/modules/library\n", encoding="utf-8")

    assert get_repository_root(project) == worktree.resolve()


def test_a_git_folder_that_is_not_a_repository_is_skipped(tmp_path: Path) -> None:
    _make_repository(tmp_path)
    project = tmp_path / "backend"
    (project / ".git").mkdir(parents=True)

    assert get_repository_root(project) == tmp_path.resolve()


def test_git_dir_from_a_hook_does_not_change_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_repository(tmp_path)
    project = tmp_path / "backend"
    project.mkdir()
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))

    assert get_repository_root(project) == tmp_path.resolve()

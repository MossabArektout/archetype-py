"""Git and filesystem date utilities for date-scoped rule execution."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path

from archetype.analysis.path_filters import is_path_excluded, normalize_exclude_patterns

_IGNORED_DIRS = {"__pycache__", "venv", ".venv", "env", ".env"}


def parse_date_string(date_str: str) -> date:
    """Parse an ISO date string in YYYY-MM-DD format."""
    # [0-9], not \d: \d also matches non-ASCII digits such as Arabic-Indic ones.
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date_str):
        raise ValueError(
            f"Invalid date '{date_str}'. Expected format: YYYY-MM-DD."
        )
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(
            f"Invalid date '{date_str}'. Expected format: YYYY-MM-DD."
        ) from exc


def get_file_last_modified_date(file_path: Path, project_root: Path) -> date:
    """Return the most recent modification date for a file using git or filesystem."""
    resolved_root = project_root.resolve()
    resolved_file = file_path.resolve()

    try:
        rel_path = resolved_file.relative_to(resolved_root)
    except ValueError:
        rel_path = resolved_file

    try:
        completed = subprocess.run(
            [
                "git",
                "log",
                "-1",
                "--format=%cd",
                "--date=short",
                str(rel_path),
            ],
            cwd=resolved_root,
            capture_output=True,
            text=True,
            check=True,
        )
        output = completed.stdout.strip()
        if output:
            return parse_date_string(output)
    except (FileNotFoundError, subprocess.CalledProcessError, ValueError):
        pass

    try:
        return datetime.fromtimestamp(resolved_file.stat().st_mtime).date()
    except OSError:
        return date.today()


def get_files_modified_after(
    date_str: str,
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
) -> set[Path]:
    """Return Python files under project_root modified strictly after date_str.

    A file with uncommitted changes, staged or not, counts as modified today:
    its last commit date says nothing about the edit not yet committed, which
    is exactly what a pre-commit hook checks.
    """
    threshold = parse_date_string(date_str)
    resolved_root = project_root.resolve()
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)
    modified_files: set[Path] = set()
    uncommitted = _files_with_uncommitted_changes(resolved_root)
    today = date.today()

    for root, dirs, files in os.walk(resolved_root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_DIRS]
        root_path = Path(root)

        for filename in files:
            if not filename.endswith(".py"):
                continue
            file_path = (root_path / filename).resolve()
            if is_path_excluded(file_path, resolved_root, normalized_excludes):
                continue
            if file_path in uncommitted:
                last_modified = today
            else:
                last_modified = get_file_last_modified_date(file_path, resolved_root)
            if last_modified > threshold:
                modified_files.add(file_path)

    return modified_files


def _files_with_uncommitted_changes(project_root: Path) -> set[Path]:
    """Return files under project_root whose working copy differs from HEAD.

    Covers staged and unstaged edits. Untracked files are not listed: they
    have no commit, so their filesystem time is used already. Outside a git
    repository, or before its first commit, the set is empty.
    """
    try:
        # --relative: paths relative to project_root, leaving out files
        # outside it. -z: paths as-is, without quoting non-ASCII names.
        output = _run_git(["diff", "--name-only", "-z", "--relative", "HEAD", "--"], project_root)
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {(project_root / rel).resolve() for rel in output.split("\0") if rel}


def _run_git(args: list[str], cwd: Path) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="surrogateescape",
        check=True,
    )
    return completed.stdout


def get_repository_root(project_root: Path) -> Path:
    """Return the enclosing Git worktree root, or the project root outside Git.

    Looks for ``.git`` instead of asking git, which can refuse to answer
    ("dubious ownership" in a CI container), be missing, or, with ``GIT_DIR``
    set in a hook, name the current folder as the root.
    """
    project_root = project_root.resolve()
    for folder in (project_root, *project_root.parents):
        git_path = folder / ".git"
        # A file in linked worktrees and submodules. A folder without HEAD is
        # not a repository, and git skips it too. os.path, unlike Path, returns
        # False for a folder it may not read.
        if os.path.isfile(git_path) or os.path.isfile(git_path / "HEAD"):
            return folder
    return project_root


def get_files_changed_from(
    ref: str,
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
) -> set[Path]:
    """Return Python files under project_root changed since the branch left ref.

    Covers commits since the merge base of ref and HEAD, plus staged, unstaged
    and untracked (not ignored) files in the working tree, so uncommitted work
    is checked too. project_root may be a subdirectory of the repository.
    """
    resolved_root = project_root.resolve()
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)
    merge_base = _run_git(["merge-base", ref, "HEAD"], resolved_root).strip()
    # Diffing the merge base against the working tree (no second revision)
    # picks up committed, staged and unstaged changes. --relative makes paths
    # relative to project_root instead of the repository top level, and leaves
    # out files outside it. -z prints paths as-is, without quoting non-ASCII.
    diffed = _run_git(
        ["diff", "--name-only", "-z", "--relative", "--diff-filter=ACMR", merge_base, "--", "*.py"],
        resolved_root,
    )
    # New files git doesn't track yet; paths are already relative to cwd.
    untracked = _run_git(
        ["ls-files", "-z", "--others", "--exclude-standard", "--", "*.py"],
        resolved_root,
    )
    changed_files: set[Path] = set()
    for rel in (diffed + "\0" + untracked).split("\0"):
        if not rel:
            continue
        changed_file = (resolved_root / rel).resolve()
        if is_path_excluded(changed_file, resolved_root, normalized_excludes):
            continue
        changed_files.add(changed_file)
    return changed_files

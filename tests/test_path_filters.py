"""Tests for path exclusion matching."""

from __future__ import annotations

from pathlib import Path

import pytest

from archetype.analysis.path_filters import (
    filter_excluded_paths,
    is_path_excluded,
    normalize_exclude_patterns,
)


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


def _excluded(project_root: Path, relative_path: str, *patterns: str) -> bool:
    return is_path_excluded(project_root / relative_path, project_root, patterns)


def test_bare_name_pattern_matches_file_or_folder_at_any_depth(
    project_root: Path,
) -> None:
    # docs/configuration.md: `migrations` -- any file or folder named
    # `migrations`, at any depth.
    assert _excluded(project_root, "migrations", "migrations")
    assert _excluded(project_root, "migrations/0001_initial.py", "migrations")
    assert _excluded(project_root, "app/migrations/0001_initial.py", "migrations")
    assert _excluded(project_root, "app/migrations", "migrations")
    assert not _excluded(project_root, "migrations_old/0001_initial.py", "migrations")
    assert not _excluded(
        project_root, "app/migrations_old/0001_initial.py", "migrations"
    )


def test_trailing_slash_pattern_matches_folder_at_any_depth(project_root: Path) -> None:
    # docs/configuration.md: `tests/` -- any folder named `tests`, at any depth.
    assert _excluded(project_root, "tests/test_app.py", "tests/")
    assert _excluded(project_root, "pkg/tests/test_app.py", "tests/")
    assert _excluded(project_root, "pkg/tests", "tests/")
    assert not _excluded(project_root, "tests_old/test_app.py", "tests/")
    assert not _excluded(project_root, "pkg/tests_old/test_app.py", "tests/")


def test_anchored_trailing_slash_pattern_matches_vendor_folder(
    project_root: Path,
) -> None:
    # docs/configuration.md: `/vendor/` -- the `vendor` folder pattern.
    assert _excluded(project_root, "vendor", "/vendor/")
    assert _excluded(project_root, "vendor/lib.py", "/vendor/")
    assert not _excluded(project_root, "vendor_extra/lib.py", "/vendor/")
    assert not _excluded(project_root, "vendors/lib.py", "/vendor/")
    assert not _excluded(project_root, "src/vendor.py", "/vendor/")
    assert not _excluded(project_root, "pkg/vendor", "/vendor/")
    assert not _excluded(project_root, "pkg/vendor/lib.py", "/vendor/")


def test_anchored_exact_pattern_matches_exact_path_and_descendants(
    project_root: Path,
) -> None:
    # docs/configuration.md: `/src/myapp/legacy` -- that exact path and
    # everything under it.
    assert _excluded(project_root, "src/myapp/legacy", "/src/myapp/legacy")
    assert _excluded(project_root, "src/myapp/legacy/old.py", "/src/myapp/legacy")
    assert not _excluded(project_root, "src/myapp/legacy2/old.py", "/src/myapp/legacy")
    assert not _excluded(project_root, "src/myapp/legacy_backup", "/src/myapp/legacy")
    assert not _excluded(
        project_root, "other/src/myapp/legacy/old.py", "/src/myapp/legacy"
    )


def test_unanchored_glob_pattern_matches_wildcard_paths(project_root: Path) -> None:
    # docs/configuration.md: `*/generated/*.py` -- paths matching the wildcard.
    assert _excluded(project_root, "src/generated/api.py", "*/generated/*.py")
    assert not _excluded(project_root, "src/generated/api.txt", "*/generated/*.py")
    assert not _excluded(project_root, "src/other/api.py", "*/generated/*.py")


def test_unanchored_glob_pattern_matches_via_double_star_prefix(
    project_root: Path,
) -> None:
    assert _excluded(project_root, "generated/api.py", "generated/*.py")
    assert _excluded(project_root, "src/generated/api.py", "generated/*.py")
    assert not _excluded(project_root, "src/generated/api.txt", "generated/*.py")


def test_anchored_glob_pattern_is_matched_from_project_root(project_root: Path) -> None:
    assert _excluded(project_root, "src/app.py", "/src/*.py")
    assert not _excluded(project_root, "src/app.txt", "/src/*.py")
    assert not _excluded(project_root, "pkg/src/app.py", "/src/*.py")


def test_glob_question_mark_and_character_class(project_root: Path) -> None:
    assert _excluded(project_root, "src/file1.py", "src/file?.py")
    assert not _excluded(project_root, "src/file12.py", "src/file?.py")
    assert _excluded(project_root, "src/a.py", "src/[ab].py")
    assert not _excluded(project_root, "src/c.py", "src/[ab].py")


def test_anchored_directory_pattern_with_multiple_segments(project_root: Path) -> None:
    assert _excluded(project_root, "src/generated", "/src/generated/")
    assert _excluded(project_root, "src/generated/api.py", "/src/generated/")
    assert not _excluded(
        project_root, "pkg/src/generated_extra/api.py", "/src/generated/"
    )
    assert not _excluded(project_root, "pkg/src/generated", "/src/generated/")
    assert not _excluded(project_root, "pkg/src/generated/api.py", "/src/generated/")


def test_path_outside_project_root_is_never_excluded(project_root: Path) -> None:
    outside = project_root.parent / "migrations" / "0001_initial.py"
    assert not is_path_excluded(outside, project_root, ["migrations"])
    assert not is_path_excluded(project_root.parent, project_root, ["*"])


def test_path_with_parent_segment_resolves_before_matching(project_root: Path) -> None:
    path = project_root / "pkg" / ".." / "migrations" / "0001_initial.py"
    assert is_path_excluded(path, project_root, ["migrations"])


def test_empty_and_slash_only_patterns_are_ignored(project_root: Path) -> None:
    assert not _excluded(project_root, "src/app.py")
    assert not _excluded(project_root, "src/app.py", "", "   ", "/", "//", "./", "././")


def test_patterns_are_normalized_before_matching(project_root: Path) -> None:
    assert _excluded(project_root, "tests/test_app.py", "  tests/  ")
    assert _excluded(project_root, "pkg/tests/test_app.py", "./tests/")
    assert _excluded(project_root, "app/migrations/0001_initial.py", "./migrations")
    assert _excluded(project_root, "src/app.py", "src/app.py", "src/app.py")


def test_normalize_exclude_patterns_removes_noise_and_duplicates() -> None:
    assert normalize_exclude_patterns(None) == ()
    assert normalize_exclude_patterns(
        ["", "  ", "\\", "/", " tests/ ", "./tests/", "tests/"]
    ) == ("/", "tests/")


def test_filter_excluded_paths_keeps_only_included_paths(project_root: Path) -> None:
    kept = project_root / "src" / "app.py"
    excluded = project_root / "vendor" / "lib.py"
    assert filter_excluded_paths(
        [kept, excluded],
        project_root=project_root,
        exclude_patterns=["/vendor/"],
    ) == {kept.resolve()}

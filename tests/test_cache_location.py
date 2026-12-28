"""Tests for ARCHETYPE_CACHE_DIR and ``archetype cache clear``."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype.project as project_module
from archetype.analysis.cache import get_cache_dir, get_cache_path
from archetype.check import cli
from archetype.project import Project


def _project(root: Path) -> Path:
    (root / "myapp").mkdir(parents=True)
    (root / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (root / "myapp" / "a.py").write_text("import myapp.b\n", encoding="utf-8")
    (root / "myapp" / "b.py").write_text("", encoding="utf-8")
    return root


def _clear(root: Path):
    return CliRunner().invoke(cli, ["cache", "clear", str(root)])


def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_cache_dir_variable_moves_the_cache_and_it_is_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path / "shop")
    location = tmp_path / "not" / "there" / "yet"
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", str(location))
    before = _files(project)

    built = Project.load(project)
    monkeypatch.setattr(project_module, "build_import_graph", None)  # a rebuild would fail
    reused = Project.load(project)

    assert set(reused.graph.edges) == set(built.graph.edges) == {("myapp.a", "myapp.b")}
    assert get_cache_path(project).is_file()
    assert get_cache_dir(project).parent == location
    assert _files(project) == before


def test_projects_sharing_a_location_do_not_replace_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    location = tmp_path / "caches"
    location.mkdir()
    (location / "notes.txt").write_text("mine", encoding="utf-8")
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", str(location))
    first, second = _project(tmp_path / "one" / "shop"), _project(tmp_path / "two" / "shop")
    Project.load(first)
    Project.load(second)

    result = _clear(first)

    assert result.exit_code == 0, result.output
    assert not get_cache_dir(first).exists()
    assert get_cache_path(second).is_file()
    # Nothing is written to, or removed from, the shared folder itself.
    assert sorted(p.name for p in location.iterdir()) == sorted(
        ["notes.txt", get_cache_dir(second).name]
    )


def test_relative_and_home_locations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path / "shop")
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", "../caches")
    assert get_cache_dir(project).parent == (tmp_path / "caches").resolve()
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", "~/caches")
    assert get_cache_dir(project).parent == Path(os.path.abspath(Path.home() / "caches"))
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", " ")
    assert get_cache_dir(project) == project.resolve() / ".archetype_cache"


def test_an_unusable_location_does_not_fail_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path / "shop")
    taken = tmp_path / "file"
    taken.write_text("mine", encoding="utf-8")
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", str(taken))

    assert Project.load(project).graph.number_of_edges() == 1
    assert taken.read_text(encoding="utf-8") == "mine"


def test_clear_deletes_the_default_cache_and_can_be_repeated(tmp_path: Path) -> None:
    project = _project(tmp_path / "shop")
    before = _files(project)
    Project.load(project)
    cache_dir = get_cache_dir(project)
    (cache_dir / ".graph.json.0123456789ab.tmp").write_text("half a wri", encoding="utf-8")

    first, second = _clear(project), _clear(project)

    assert first.exit_code == second.exit_code == 0
    assert "Deleted the cache" in first.output
    assert "No cache to clear" in second.output
    assert not cache_dir.exists()
    assert _files(project) == before


@pytest.mark.parametrize("name", ["notes.txt", "graph.json.bak", "folder/graph.json"])
def test_clear_keeps_a_cache_folder_that_holds_other_files(tmp_path: Path, name: str) -> None:
    project = _project(tmp_path / "shop")
    Project.load(project)
    added = get_cache_dir(project) / name
    added.parent.mkdir(exist_ok=True)
    added.write_text("mine", encoding="utf-8")
    before = _files(project)

    result = _clear(project)

    assert result.exit_code == 1
    assert "did not create" in result.output
    assert name.split("/")[0] in result.output
    assert _files(project) == before


@pytest.mark.parametrize("tag", [None, "Signature: 8a477f597d28d172789f06886806bc55\n# by ruff\n"])
def test_clear_keeps_a_folder_without_archetypes_tag(tmp_path: Path, tag: str | None) -> None:
    project = _project(tmp_path / "shop")
    cache_dir = get_cache_dir(project)
    cache_dir.mkdir()
    (cache_dir / "graph.json").write_text("{}", encoding="utf-8")
    if tag is not None:
        (cache_dir / "CACHEDIR.TAG").write_text(tag, encoding="utf-8")
    before = _files(project)

    result = _clear(project)

    assert result.exit_code == 1
    assert "CACHEDIR.TAG" in result.output
    assert _files(project) == before


def test_clear_does_not_follow_a_link(tmp_path: Path) -> None:
    project, other = _project(tmp_path / "shop"), _project(tmp_path / "other")
    Project.load(other)
    link, target = get_cache_dir(project), get_cache_dir(other)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))  # needs no extra rights
    else:
        link.symlink_to(target, target_is_directory=True)

    result = _clear(project)

    assert result.exit_code == 1
    assert get_cache_path(other).is_file()


def test_clear_leaves_a_plain_file_alone(tmp_path: Path) -> None:
    project = _project(tmp_path / "shop")
    get_cache_dir(project).write_text("mine", encoding="utf-8")

    result = _clear(project)

    assert result.exit_code == 1
    assert get_cache_dir(project).read_text(encoding="utf-8") == "mine"


def test_doctor_shows_the_location_in_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path / "shop")
    monkeypatch.setenv("ARCHETYPE_CACHE_DIR", str(tmp_path / "caches"))
    Project.load(project)

    result = CliRunner().invoke(cli, ["doctor", str(project)])

    assert f"Cache: valid ({get_cache_path(project).resolve().as_posix()})" in result.output

"""Tests for the built-in layers rule."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import archetype.dsl.query as query_module
from archetype.dsl.query import load_project
from archetype.rules import layers


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


def _make_project_copy(tmp_path: Path) -> Path:
    project_path = tmp_path / "project"
    shutil.copytree(_fixture_root() / "simple_project", project_path / "simple_project")
    return project_path


def test_are_ordered_raises_when_lower_layer_imports_upper_layer(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    db_file = project_path / "simple_project" / "db.py"
    original = db_file.read_text(encoding="utf-8")
    db_file.write_text(
        original + "\nfrom simple_project import api\n",
        encoding="utf-8",
    )

    load_project(project_path)

    with pytest.raises(AssertionError):
        layers(["simple_project.api", "simple_project.services", "simple_project.db"]).are_ordered()

    db_file.write_text(original, encoding="utf-8")


def test_are_ordered_passes_when_imports_flow_downward_only(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    # are_ordered() allows layer-skipping imports such as API -> DB; see
    # are_adjacent() below for the strict, no-skipping variant.
    layers(["simple_project.api", "simple_project.services", "simple_project.db"]).are_ordered()


def test_violation_message_includes_source_target_and_direction(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    db_file = project_path / "simple_project" / "db.py"
    original = db_file.read_text(encoding="utf-8")
    db_file.write_text(
        original + "\nfrom simple_project import api\n",
        encoding="utf-8",
    )

    load_project(project_path)

    with pytest.raises(AssertionError) as excinfo:
        layers(["simple_project.api", "simple_project.services", "simple_project.db"]).are_ordered()

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert "simple_project.db" in violations[0].message
    assert "simple_project.api" in violations[0].message
    assert "upward" in violations[0].message
    assert Path(violations[0].file).resolve() == db_file.resolve()
    assert violations[0].line > 0

    db_file.write_text(original, encoding="utf-8")


def test_are_ordered_supports_wildcard_layer_patterns(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    db_file = project_path / "simple_project" / "db.py"
    original = db_file.read_text(encoding="utf-8")
    db_file.write_text(
        original + "\nfrom simple_project import api\n",
        encoding="utf-8",
    )

    load_project(project_path)

    with pytest.raises(AssertionError):
        layers(["simple_project.a*", "simple_project.services", "simple_project.db"]).are_ordered()

    db_file.write_text(original, encoding="utf-8")


def test_are_adjacent_raises_when_top_layer_skips_middle_layer(tmp_path: Path) -> None:
    # The unmodified fixture has api.py importing db.py directly, skipping
    # over the services layer in between.
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError) as excinfo:
        layers(
            ["simple_project.api", "simple_project.services", "simple_project.db"]
        ).are_adjacent()

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    messages = [v.message for v in violations]
    assert any(
        "simple_project.api" in message
        and "simple_project.db" in message
        and "skipped layer" in message
        and "simple_project.services" in message
        for message in messages
    )


def test_are_adjacent_passes_when_every_import_routes_through_the_next_layer(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    api_file = project_path / "simple_project" / "api.py"
    filtered = "\n".join(
        line
        for line in api_file.read_text(encoding="utf-8").splitlines()
        if "from simple_project import db" not in line
    )
    api_file.write_text(filtered + "\n", encoding="utf-8")

    load_project(project_path)

    layers(
        ["simple_project.api", "simple_project.services", "simple_project.db"]
    ).are_adjacent()


def test_are_adjacent_still_catches_upward_imports(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    db_file = project_path / "simple_project" / "db.py"
    db_file.write_text(
        db_file.read_text(encoding="utf-8") + "\nfrom simple_project import api\n",
        encoding="utf-8",
    )

    load_project(project_path)

    with pytest.raises(AssertionError) as excinfo:
        layers(
            ["simple_project.api", "simple_project.services", "simple_project.db"]
        ).are_adjacent()

    violations = getattr(excinfo.value, "violations", [])
    assert any("upward" in v.message for v in violations)


def _layered_project_with_helper_chain(write_modules, root: Path) -> None:
    # low imports a helper outside every layer, and the helper imports high.
    write_modules(
        root,
        {
            "myapp.high.views": "",
            "myapp.mid.service": "from myapp.low import store\n",
            "myapp.low.store": "from myapp.utils import helper\n",
            "myapp.utils.helper": "from myapp.high import views\n",
        },
    )


def test_are_ordered_ignores_indirect_chains_by_default(write_modules, tmp_path: Path) -> None:
    _layered_project_with_helper_chain(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    layers(["myapp.high", "myapp.mid", "myapp.low"]).are_ordered()


def test_are_ordered_indirect_reports_chains_through_unlayered_modules(
    write_modules, tmp_path: Path
) -> None:
    _layered_project_with_helper_chain(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        layers(["myapp.high", "myapp.mid", "myapp.low"]).are_ordered(indirect=True)

    violations = error.value.violations
    assert [violation.message for violation in violations] == [
        "myapp.low.store → myapp.utils.helper → myapp.high.views"
    ]
    assert violations[0].module == "myapp.low.store"
    assert violations[0].target == "myapp.high.views"
    assert violations[0].line == 1
    assert violations[0].file.name == "store.py"


def test_are_ordered_indirect_does_not_repeat_direct_violations(
    write_modules, tmp_path: Path
) -> None:
    # low -> mid is a direct upward import; mid -> high is not reported again
    # as a chain from low, because the chain runs through a layered module.
    write_modules(
        tmp_path,
        {
            "myapp.high.views": "",
            "myapp.mid.service": "",
            "myapp.low.store": "from myapp.mid import service\n",
        },
    )
    (tmp_path / "myapp" / "mid" / "service.py").write_text(
        "from myapp.high import views\n", encoding="utf-8"
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        layers(["myapp.high", "myapp.mid", "myapp.low"]).are_ordered(indirect=True)

    assert sorted((v.module, v.target) for v in error.value.violations) == [
        ("myapp.low.store", "myapp.mid.service"),
        ("myapp.mid.service", "myapp.high.views"),
    ]


def test_are_ordered_indirect_follows_the_package_init(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.high.views": "",
            "myapp.mid.service": "from myapp.helpers import sub\n",
            "myapp.low.store": "",
            "myapp.helpers": "from myapp.high import views\n",
            "myapp.helpers.sub": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        layers(["myapp.high", "myapp.mid", "myapp.low"]).are_ordered(indirect=True)

    assert [violation.message for violation in error.value.violations] == [
        "myapp.mid.service → myapp.helpers → myapp.high.views"
    ]


def test_are_ordered_indirect_builds_the_dependency_graph_once(
    write_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.high.views": "",
            "myapp.mid.service": "",
            "myapp.low.store": "from myapp.helpers import sub\n",
            "myapp.helpers": "from myapp.high import views\n",
            "myapp.helpers.sub": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    calls: list[object] = []
    build = query_module._dependency_graph

    def counting_build(graph):
        calls.append(graph)
        return build(graph)

    monkeypatch.setattr(query_module, "_dependency_graph", counting_build)

    with pytest.raises(AssertionError):
        layers(["myapp.high", "myapp.mid", "myapp.low"]).are_ordered(indirect=True)

    # Three layer modules are searched; the expanded graph is built once.
    assert len(calls) == 1

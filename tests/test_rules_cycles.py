"""Tests for the built-in circular import detection rule."""

from __future__ import annotations

import shutil
from pathlib import Path

import networkx as nx
import pytest

from archetype.dsl.query import load_project
from archetype.rules import no_cycles
from archetype.rules.cycles import _cut_summary, _imports_to_cut


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


def _make_project_copy(tmp_path: Path) -> Path:
    project_path = tmp_path / "project"
    shutil.copytree(_fixture_root() / "simple_project", project_path / "simple_project")
    return project_path


def _add_simple_project_cycle(project_path: Path) -> None:
    db_file = project_path / "simple_project" / "db.py"
    db_file.write_text(
        db_file.read_text(encoding="utf-8") + "\nfrom simple_project import api\n",
        encoding="utf-8",
    )


def test_no_cycles_passes_on_original_simple_project(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    no_cycles()


def test_no_cycles_raises_on_modified_fixture_with_cycle(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _add_simple_project_cycle(project_path)
    load_project(project_path)

    with pytest.raises(AssertionError):
        no_cycles()


def test_no_cycles_violation_message_shows_full_human_readable_chain(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _add_simple_project_cycle(project_path)
    load_project(project_path)

    with pytest.raises(AssertionError) as excinfo:
        no_cycles()

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    message = violations[0].message
    assert " imports " in message
    parts = message.split(" imports ")
    assert len(parts) >= 3
    assert parts[0] == parts[-1]


def test_no_cycles_violation_includes_source_location(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _add_simple_project_cycle(project_path)
    load_project(project_path)

    with pytest.raises(AssertionError) as excinfo:
        no_cycles()

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert str(violations[0].file) != "<unknown>"
    assert violations[0].line > 0


def test_no_cycles_with_pattern_ignores_cycles_outside_pattern(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)

    other_pkg = project_path / "other"
    other_pkg.mkdir(parents=True, exist_ok=True)
    (other_pkg / "__init__.py").write_text("", encoding="utf-8")
    (other_pkg / "a.py").write_text("from other import b\n", encoding="utf-8")
    (other_pkg / "b.py").write_text("from other import a\n", encoding="utf-8")

    load_project(project_path)

    no_cycles("simple_project")


def _flask_blueprint_project(
    write_modules, tmp_path: Path, *, blog_views_imports_app: bool
) -> None:
    views = "from myapp.blog import bp\n"
    if blog_views_imports_app:
        views = "from myapp import create_app\n" + views
    write_modules(
        tmp_path,
        {
            "myapp": "def create_app():\n    from myapp.blog import bp\n",
            "myapp.blog": "bp = object()\n\nfrom myapp.blog import views\n",
            "myapp.blog.views": views,
        },
    )


def test_no_cycles_reports_the_blueprint_init_cycle_by_default(write_modules, tmp_path: Path) -> None:
    _flask_blueprint_project(write_modules, tmp_path, blog_views_imports_app=False)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        no_cycles("myapp")

    chains = [violation.message for violation in error.value.violations]
    assert chains == ["myapp.blog imports myapp.blog.views imports myapp.blog"]


def test_allow_init_cycles_skips_a_package_and_its_own_submodule(write_modules, tmp_path: Path) -> None:
    _flask_blueprint_project(write_modules, tmp_path, blog_views_imports_app=False)
    load_project(tmp_path, no_cache=True)

    no_cycles("myapp", allow_init_cycles=True)


def test_allow_init_cycles_still_reports_longer_cycles(write_modules, tmp_path: Path) -> None:
    _flask_blueprint_project(write_modules, tmp_path, blog_views_imports_app=True)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        no_cycles("myapp", allow_init_cycles=True)

    chains = [violation.message for violation in error.value.violations]
    assert chains == ["myapp imports myapp.blog imports myapp.blog.views imports myapp"]


def test_allow_init_cycles_still_reports_two_cycles_between_siblings(
    write_modules, tmp_path: Path
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.a": "from myapp import b\n",
            "myapp.b": "from myapp import a\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError):
        no_cycles("myapp", allow_init_cycles=True)


def test_no_cycles_names_the_import_to_remove(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.a": "from myapp import b\n",
            "myapp.b": "from myapp import a\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        no_cycles("myapp")

    context = getattr(error.value, "violation_context", [])
    assert context[0] == "2 modules import each other: myapp.a, myapp.b."
    suggestion = context[1]
    assert suggestion.startswith("Removing these 1 import makes this group acyclic: ")
    assert "imports myapp.a" in suggestion or "imports myapp.b" in suggestion
    # the suggestion points at the file that carries the import, not at the machine's
    # own layout, so it can be pasted into an editor from anywhere.
    assert str(tmp_path) not in suggestion
    assert "myapp/a.py:1" in suggestion or "myapp/b.py:1" in suggestion


def test_no_cycles_cuts_one_import_from_a_ring_of_four(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.a": "from myapp import b\n",
            "myapp.b": "from myapp import c\n",
            "myapp.c": "from myapp import d\n",
            "myapp.d": "from myapp import a\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        no_cycles("myapp")

    context = getattr(error.value, "violation_context", [])
    assert context[0] == "4 modules import each other: myapp.a, myapp.b, myapp.c, myapp.d."
    assert context[1].startswith("Removing these 1 import makes this group acyclic: ")


def test_imports_to_cut_breaks_every_cycle_and_keeps_every_other_import() -> None:
    graph = nx.DiGraph()
    graph.add_edges_from(
        [("hub", "a"), ("hub", "b"), ("a", "hub"), ("b", "hub"), ("a", "b"), ("b", "a")]
    )

    cuts = _imports_to_cut(graph)

    remaining = graph.copy()
    remaining.remove_edges_from(cuts)
    assert nx.is_directed_acyclic_graph(remaining)
    for source, target in cuts:
        with_edge = graph.copy()
        with_edge.remove_edges_from(cuts)
        with_edge.add_edge(source, target)
        assert not nx.is_directed_acyclic_graph(with_edge)


def test_cut_summary_names_a_few_imports_and_counts_the_rest() -> None:
    graph = nx.DiGraph()
    cuts = []
    for index in range(12):
        source, target = f"m{index}", f"m{index + 1}"
        graph.add_edge(source, target, file=f"pkg/{source}.py", line=index + 1)
        cuts.append((source, target))

    summary = _cut_summary(graph, cuts)

    assert summary.startswith("Removing these 12 imports makes this group acyclic: ")
    assert "pkg/m0.py:1 (m0 imports m1)" in summary
    assert "and 4 more" in summary

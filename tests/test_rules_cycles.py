"""Tests for the built-in circular import detection rule."""

from __future__ import annotations

import random
import shutil
from pathlib import Path

import networkx as nx
import pytest

from archetype.analysis.models import ArchitectureViolation, RuleResult
from archetype.baseline import (
    apply_baseline,
    build_baseline_payload,
    load_baseline,
    write_baseline,
)
from archetype.dsl.query import load_project
from archetype.rules import no_cycles
from archetype.rules.cycles import (
    _cut_summary,
    _cycle_groups,
    _example_cycle,
    _has_reported_cycle,
    _imports_to_cut,
    _is_init_cycle,
)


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
        no_cycles("myapp", allow_init_cycles=True, report="cycles")

    chains = [violation.message for violation in error.value.violations]
    assert chains == ["myapp imports myapp.blog imports myapp.blog.views imports myapp"]


def test_allow_init_cycles_shows_a_longer_cycle_for_the_group(write_modules, tmp_path: Path) -> None:
    _flask_blueprint_project(write_modules, tmp_path, blog_views_imports_app=True)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        no_cycles("myapp", allow_init_cycles=True)

    [violation] = error.value.violations
    # The group's most connected module is on the allowed init cycle too: the
    # cycle shown for the group is the longer one, never the allowed one.
    assert violation.message == "myapp.blog imports myapp.blog.views imports myapp imports myapp.blog"
    # The allowed import from views back to the package can stay.
    assert error.value.violation_context[1] == (
        "One way to break every cycle in this group is to remove this import: "
        "myapp/blog/views.py:1 (myapp.blog.views imports myapp)."
    )


def test_allow_init_cycles_passes_a_package_with_several_init_cycles(
    write_modules, tmp_path: Path
) -> None:
    # The package and its two submodules form one group, but its only
    # cycles are the two allowed ones.
    write_modules(
        tmp_path,
        {
            "myapp.blog": "from myapp.blog import views, forms\n",
            "myapp.blog.views": "from myapp.blog import bp\n",
            "myapp.blog.forms": "from myapp.blog import bp\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    no_cycles("myapp", allow_init_cycles=True)
    no_cycles("myapp", allow_init_cycles=True, report="cycles")
    with pytest.raises(AssertionError):
        no_cycles("myapp")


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
    assert suggestion.startswith("One way to break every cycle in this group is to remove this import: ")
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
    assert context[1].startswith("One way to break every cycle in this group is to remove this import: ")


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

    assert summary.startswith(
        "One way to break every cycle in this group is to remove these 12 imports: "
    )
    assert "pkg/m0.py:1 (m0 imports m1)" in summary
    assert "and 4 more" in summary


def _reported_cycles(graph: nx.DiGraph, allow_init_cycles: bool) -> list[list[str]]:
    return [
        cycle
        for cycle in nx.simple_cycles(graph)
        if not (allow_init_cycles and _is_init_cycle(cycle))
    ]


def test_imports_to_cut_keeps_an_allowed_init_import() -> None:
    graph = nx.DiGraph()
    graph.add_edges_from(
        [
            ("myapp", "myapp.blog"),
            ("myapp.blog", "myapp.blog.views"),
            ("myapp.blog.views", "myapp.blog"),
            ("myapp.blog.views", "myapp"),
        ]
    )

    cuts = _imports_to_cut(graph, allow_init_cycles=True)

    remaining = graph.copy()
    remaining.remove_edges_from(cuts)
    assert _reported_cycles(remaining, allow_init_cycles=True) == []
    for cut in cuts:
        with_edge = remaining.copy()
        with_edge.add_edge(*cut)
        assert _reported_cycles(with_edge, allow_init_cycles=True)


def test_has_reported_cycle_agrees_with_listing_every_cycle() -> None:
    # Packages and their submodules, so that random imports form allowed init
    # cycles, longer cycles through them, and both.
    modules = ["p", "p.a", "p.b", "p.a.x", "q", "q.c"]
    rng = random.Random(132)
    for _ in range(400):
        graph = nx.DiGraph()
        graph.add_nodes_from(modules)
        graph.add_edges_from(
            (source, target)
            for source in modules
            for target in modules
            if source != target and rng.random() < 0.2
        )
        for allow_init_cycles in (False, True):
            expected = bool(_reported_cycles(graph, allow_init_cycles))
            assert _has_reported_cycle(graph, allow_init_cycles) == expected
            _assert_groups_are_reported_correctly(graph, allow_init_cycles)


def _assert_groups_are_reported_correctly(graph: nx.DiGraph, allow_init_cycles: bool) -> None:
    groups = _cycle_groups(graph, allow_init_cycles)
    # Every reported cycle is in exactly one group.
    cycles = _reported_cycles(graph, allow_init_cycles)
    for cycle in cycles:
        assert sum(set(cycle) <= set(group.nodes) for group in groups) == 1
    for group in groups:
        example = _example_cycle(group, allow_init_cycles)
        assert not (allow_init_cycles and _is_init_cycle(example))
        assert all(group.has_edge(a, b) for a, b in zip(example, example[1:] + example[:1], strict=True))
        cuts = _imports_to_cut(group, allow_init_cycles)
        remaining = group.copy()
        remaining.remove_edges_from(cuts)
        assert not _reported_cycles(remaining, allow_init_cycles)
        for cut in cuts:
            with_edge = remaining.copy()
            with_edge.add_edge(*cut)
            assert _reported_cycles(with_edge, allow_init_cycles)


def test_cycle_groups_include_a_module_that_imports_itself() -> None:
    graph = nx.DiGraph()
    graph.add_edges_from([("pkg.a", "pkg.a"), ("pkg.a", "pkg.b")])

    [group] = _cycle_groups(graph, allow_init_cycles=False)

    assert list(group.nodes) == ["pkg.a"]
    assert _imports_to_cut(group) == [("pkg.a", "pkg.a")]


# --- one violation per group (the default) and report="cycles" ----------------


def _two_groups(write_modules, tmp_path: Path) -> None:
    # myapp.a, myapp.b and myapp.c import each other through several cycles;
    # myapp.x and myapp.y form a second, separate group.
    write_modules(
        tmp_path,
        {
            "myapp.a": "from myapp import b, c\n",
            "myapp.b": "from myapp import a, c\n",
            "myapp.c": "from myapp import a\n",
            "myapp.x": "from myapp import y\n",
            "myapp.y": "from myapp import x\n",
            "myapp.free": "from myapp import a\n",
        },
    )


def test_no_cycles_reports_one_violation_per_group(write_modules, tmp_path: Path) -> None:
    _two_groups(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(ArchitectureViolation) as error:
        no_cycles("myapp")

    violations = error.value.violations
    assert [violation.fingerprint for violation in violations] == [
        "myapp.a, myapp.b, myapp.c",
        "myapp.x, myapp.y",
    ]
    assert str(error.value) == "Detected 2 group(s) of modules that import each other in a cycle."
    # Each violation still shows one cycle of its group, as a chain the
    # reports render as a path.
    for violation in violations:
        modules = violation.message.split(" imports ")
        assert modules[0] == modules[-1] == violation.module
        assert set(modules) <= set(violation.fingerprint.split(", "))
    assert error.value.violation_context[0] == "3 modules import each other: myapp.a, myapp.b, myapp.c."
    assert error.value.violation_context[2] == "2 modules import each other: myapp.x, myapp.y."


def test_no_cycles_report_cycles_lists_every_cycle(write_modules, tmp_path: Path) -> None:
    _two_groups(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(ArchitectureViolation) as error:
        no_cycles("myapp", report="cycles")

    chains = sorted(violation.message for violation in error.value.violations)
    assert chains == [
        "myapp.a imports myapp.b imports myapp.a",
        "myapp.a imports myapp.b imports myapp.c imports myapp.a",
        "myapp.a imports myapp.c imports myapp.a",
        "myapp.x imports myapp.y imports myapp.x",
    ]
    assert all(violation.fingerprint is None for violation in error.value.violations)
    assert str(error.value) == "Detected 4 circular import cycle(s)."


def test_no_cycles_rejects_an_unknown_report(write_modules, tmp_path: Path) -> None:
    _two_groups(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(ValueError, match="report=.*'groups' or 'cycles'"):
        no_cycles("myapp", report="all")


def test_group_violation_counts_every_file_of_the_group(write_modules, tmp_path: Path) -> None:
    _two_groups(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(ArchitectureViolation) as error:
        no_cycles("myapp")

    group = error.value.violations[0]
    # --changed-from keeps the group when any of its files changed, also one
    # that is not on the cycle shown. A module outside the group is not one.
    assert {path.name for path in group.edge_files} == {"a.py", "b.py", "c.py"}


def _baseline_for(tmp_path: Path, error: ArchitectureViolation) -> Path:
    result = RuleResult("no-cycles", passed=False, violations=list(error.violations))
    path = tmp_path / "baseline.json"
    write_baseline(path, build_baseline_payload([result], tmp_path))
    return path


def _new_after_baseline(tmp_path: Path, baseline: Path) -> list[str | None]:
    with pytest.raises(ArchitectureViolation) as error:
        no_cycles("myapp")
    result = RuleResult("no-cycles", passed=False, violations=list(error.value.violations))
    apply_baseline([result], load_baseline(baseline), tmp_path)
    return [violation.fingerprint for violation in result.violations]


def test_baseline_keeps_a_group_suppressed_while_its_cycles_change(
    write_modules, tmp_path: Path
) -> None:
    _two_groups(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)
    with pytest.raises(ArchitectureViolation) as error:
        no_cycles("myapp")
    baseline = _baseline_for(tmp_path, error.value)

    # Different imports inside the same group: other cycles, other lines,
    # likely another cycle shown, but the same modules.
    (tmp_path / "myapp" / "a.py").write_text("\n\nfrom myapp import c\n", encoding="utf-8")
    (tmp_path / "myapp" / "c.py").write_text("from myapp import a, b\n", encoding="utf-8")
    load_project(tmp_path, no_cache=True)

    assert _new_after_baseline(tmp_path, baseline) == []


def test_baseline_reports_a_group_again_when_a_module_joins_it(
    write_modules, tmp_path: Path
) -> None:
    _two_groups(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)
    with pytest.raises(ArchitectureViolation) as error:
        no_cycles("myapp")
    baseline = _baseline_for(tmp_path, error.value)

    (tmp_path / "myapp" / "c.py").write_text("from myapp import a, free\n", encoding="utf-8")
    load_project(tmp_path, no_cache=True)

    assert _new_after_baseline(tmp_path, baseline) == ["myapp.a, myapp.b, myapp.c, myapp.free"]

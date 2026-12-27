"""Tests for the Archetype query DSL."""

from pathlib import Path

import pytest

import archetype.dsl.query as query_module
from archetype.dsl.query import imports, load_project
from archetype.rules import no_cycles


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


@pytest.fixture(autouse=True)
def clear_loaded_graph() -> None:
    query_module._current_graph = None
    query_module._project_root = None
    yield
    query_module._current_graph = None
    query_module._project_root = None


def test_must_not_import_raises_for_direct_api_to_db_dependency() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError):
        imports("simple_project.api").must_not_import("simple_project.db")


def test_must_not_import_violation_includes_non_empty_file_and_line() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project.api").must_not_import("simple_project.db")

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert violations[0].file is not None
    assert violations[0].line != 0


def test_must_not_import_violation_file_points_to_source_module_file() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project.api").must_not_import("simple_project.db")

    violations = getattr(excinfo.value, "violations", [])
    expected_file = (_fixture_root() / "simple_project" / "api.py").resolve()
    assert violations
    assert Path(violations[0].file).resolve() == expected_file


def test_must_not_import_passes_when_dependency_does_not_exist() -> None:
    load_project(_fixture_root())

    imports("simple_project.main").must_not_import("simple_project.db")


def test_has_no_cycles_raises_when_cycle_exists_and_passes_when_none() -> None:
    load_project(_fixture_root())
    imports("simple_project").has_no_cycles()

    assert query_module._current_graph is not None
    query_module._current_graph.add_edge("simple_project.db", "simple_project.api")

    with pytest.raises(AssertionError):
        imports("simple_project").has_no_cycles()


def test_must_only_import_from_raises_and_passes_for_valid_edges() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project.api").must_only_import_from("simple_project.services")
    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert "outside the allowed set" not in violations[0].message
    assert getattr(excinfo.value, "violation_context", []) == [
        "Allowed imports for 'simple_project.api': simple_project.services."
    ]

    imports("simple_project.services").must_only_import_from(
        "simple_project.db",
        "simple_project.internal",
    )


def test_must_not_import_supports_single_star_wildcard_source_pattern() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError):
        imports("simple_project.*").must_not_import("simple_project.db")


def test_must_not_depend_on_raises_for_transitive_dependency() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError):
        imports("simple_project.main").must_not_depend_on("simple_project.db")


def test_must_not_depend_on_builds_the_dependency_graph_once(
    write_modules, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.a": "from myapp.b import x\n",
            "myapp.b": "",
            "myapp.db": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    calls: list[object] = []
    build = query_module._dependency_graph

    def counting_build(graph):
        calls.append(graph)
        return build(graph)

    monkeypatch.setattr(query_module, "_dependency_graph", counting_build)

    for _ in range(3):
        imports("myapp.a").must_not_depend_on("myapp.db")

    # Three rules run against the same import graph; the expansion is built once.
    assert len(calls) == 1


def test_expanded_graph_is_rebuilt_after_the_graph_changes() -> None:
    import networkx as nx

    graph = nx.DiGraph()
    graph.add_edge("myapp.a", "myapp.b.x")
    graph.add_node("myapp.b")
    first = query_module._expanded_graph(graph)
    assert query_module._expanded_graph(graph) is first

    graph.add_edge("myapp.a", "myapp.c")
    second = query_module._expanded_graph(graph)
    assert second is not first
    assert second.has_edge("myapp.a", "myapp.c")


def test_expanded_graph_is_rebuilt_when_edges_change_but_counts_do_not() -> None:
    import networkx as nx

    graph = nx.DiGraph()
    graph.add_edge("myapp.a", "myapp.b")
    graph.add_edge("myapp.c", "myapp.d")
    first = query_module._expanded_graph(graph)

    # Same node and edge counts, different imports: the stale entry must not be reused.
    graph.remove_edge("myapp.a", "myapp.b")
    graph.remove_edge("myapp.c", "myapp.d")
    graph.add_edge("myapp.a", "myapp.d")
    graph.add_edge("myapp.c", "myapp.b")
    second = query_module._expanded_graph(graph)
    assert second is not first
    assert second.has_edge("myapp.a", "myapp.d")
    assert not second.has_edge("myapp.a", "myapp.b")


def test_must_not_depend_on_passes_when_no_transitive_dependency_exists() -> None:
    load_project(_fixture_root())

    imports("simple_project.db").must_not_depend_on("simple_project.api")


def test_must_not_depend_on_catches_direct_dependencies_too() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError):
        imports("simple_project.api").must_not_depend_on("simple_project.db")


def test_must_not_depend_on_violation_message_shows_full_dependency_path() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project.main").must_not_depend_on("simple_project.db")

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert "→" in violations[0].message
    assert "simple_project.main → simple_project.api → simple_project.db" in violations[0].message


def test_must_not_depend_on_violation_points_to_first_import_in_path() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project.main").must_not_depend_on("simple_project.db")

    violations = getattr(excinfo.value, "violations", [])
    expected_file = (_fixture_root() / "simple_project" / "main.py").resolve()
    assert violations
    assert Path(violations[0].file).resolve() == expected_file
    assert violations[0].line > 0


def test_must_not_depend_on_without_load_project_raises_runtime_error() -> None:
    with pytest.raises(RuntimeError) as excinfo:
        imports("simple_project.api").must_not_depend_on("simple_project.db")
    assert "archetype check" in str(excinfo.value)


def test_must_only_import_from_supports_double_star_allowed_pattern() -> None:
    load_project(_fixture_root())

    imports("simple_project.services").must_only_import_from(
        "simple_project.db",
        "simple_project.**.tokens",
    )


def test_imports_without_load_project_raises_runtime_error() -> None:
    with pytest.raises(RuntimeError) as excinfo:
        imports("simple_project.api")
    assert "archetype check" in str(excinfo.value)


def test_builtin_rule_without_load_project_raises_runtime_error_with_helpful_message() -> None:
    with pytest.raises(RuntimeError) as excinfo:
        no_cycles()
    assert "archetype check" in str(excinfo.value)


def test_max_depth_raises_for_imports_deeper_than_the_limit() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project").max_depth(2)

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert all("simple_project.internal.tokens" in v.message for v in violations)
    assert {v.module for v in violations} == {"simple_project.api", "simple_project.services"}


def test_max_depth_passes_when_no_import_exceeds_the_limit() -> None:
    load_project(_fixture_root())

    imports("simple_project").max_depth(3)


def test_max_depth_rejects_non_positive_limit() -> None:
    load_project(_fixture_root())

    with pytest.raises(ValueError, match="max_segments"):
        imports("simple_project").max_depth(0)


def test_fan_in_at_most_raises_for_modules_imported_too_often() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project").fan_in_at_most(1)

    violations = getattr(excinfo.value, "violations", [])
    assert {v.module for v in violations} == {
        "simple_project.db",
        "simple_project.internal.tokens",
    }
    assert all("Fan-in violation" in v.message for v in violations)


def test_fan_in_at_most_passes_when_nothing_exceeds_the_limit() -> None:
    load_project(_fixture_root())

    imports("simple_project").fan_in_at_most(2)


def test_fan_in_at_most_violation_points_to_the_module_file_not_an_edge() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project").fan_in_at_most(1)

    violations = getattr(excinfo.value, "violations", [])
    db_violation = next(v for v in violations if v.module == "simple_project.db")
    expected_file = (_fixture_root() / "simple_project" / "db.py").resolve()
    assert Path(db_violation.file).resolve() == expected_file
    assert db_violation.line == 0


def test_fan_out_at_most_raises_for_modules_that_import_too_much() -> None:
    load_project(_fixture_root())

    with pytest.raises(AssertionError) as excinfo:
        imports("simple_project").fan_out_at_most(2)

    violations = getattr(excinfo.value, "violations", [])
    assert {v.module for v in violations} == {"simple_project.api"}
    assert "Fan-out violation" in violations[0].message


def test_fan_out_at_most_passes_when_nothing_exceeds_the_limit() -> None:
    load_project(_fixture_root())

    imports("simple_project").fan_out_at_most(3)


def test_fan_in_and_fan_out_reject_negative_limits() -> None:
    load_project(_fixture_root())

    with pytest.raises(ValueError, match="fan_in_at_most"):
        imports("simple_project").fan_in_at_most(-1)

    with pytest.raises(ValueError, match="fan_out_at_most"):
        imports("simple_project").fan_out_at_most(-1)


def test_must_not_depend_on_catches_mixed_from_import(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("import database\nVALUE = 1\n", encoding="utf-8")
    (pkg / "child.py").write_text("", encoding="utf-8")
    (tmp_path / "database.py").write_text("", encoding="utf-8")
    (tmp_path / "consumer.py").write_text("from pkg import child, VALUE\n", encoding="utf-8")

    load_project(tmp_path, packages=["pkg", "database", "consumer"])

    with pytest.raises(AssertionError):
        imports("consumer").must_not_depend_on("database")


def _write_package_init_project(tmp_path: Path, init_source: str = "import database\nVALUE = 1\n") -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(init_source, encoding="utf-8")
    (pkg / "child.py").write_text("thing = object()\n", encoding="utf-8")
    (tmp_path / "database.py").write_text("", encoding="utf-8")


@pytest.mark.parametrize(
    "statement",
    [
        "import pkg\n",
        "from pkg import VALUE\n",
        "from pkg import child, VALUE\n",
        "import pkg.child\n",
        "from pkg import child\n",
        "from pkg.child import thing\n",
    ],
)
def test_must_not_depend_on_follows_the_package_init(tmp_path: Path, statement: str) -> None:
    _write_package_init_project(tmp_path)
    (tmp_path / "consumer.py").write_text(statement, encoding="utf-8")

    load_project(tmp_path, no_cache=True, packages=["pkg", "database", "consumer"])

    with pytest.raises(AssertionError) as excinfo:
        imports("consumer").must_not_depend_on("database")

    violations = getattr(excinfo.value, "violations", [])
    assert [violation.message for violation in violations] == ["consumer → pkg → database"]
    assert violations[0].file.name == "consumer.py"
    assert violations[0].line == 1


def test_must_not_import_stays_direct_for_a_submodule_only_import(tmp_path: Path) -> None:
    _write_package_init_project(tmp_path)
    (tmp_path / "consumer.py").write_text("import pkg.child\n", encoding="utf-8")

    load_project(tmp_path, no_cache=True, packages=["pkg", "database", "consumer"])

    # The graph records the import as written, so this rule still reports only
    # the submodule and never what the package's initializer imports.
    imports("consumer").must_not_import("database")

    with pytest.raises(AssertionError):
        imports("consumer").must_not_import("pkg.child")


def test_must_not_depend_on_ignores_a_package_whose_init_imports_nothing(tmp_path: Path) -> None:
    _write_package_init_project(tmp_path, init_source="VALUE = 1\n")
    (tmp_path / "consumer.py").write_text("import pkg.child\n", encoding="utf-8")

    load_project(tmp_path, no_cache=True, packages=["pkg", "database", "consumer"])

    imports("consumer").must_not_depend_on("database")


def test_must_not_depend_on_follows_every_package_above_the_submodule(
    write_modules, tmp_path: Path
) -> None:
    write_modules(
        tmp_path,
        {
            "pkg": "import database\n",
            "pkg.sub": "",
            "pkg.sub.mod": "",
            "database": "",
            "consumer": "import pkg.sub.mod\n",
        },
    )
    load_project(tmp_path, no_cache=True, packages=["pkg", "database", "consumer"])

    with pytest.raises(AssertionError) as excinfo:
        imports("consumer").must_not_depend_on("database")

    violations = getattr(excinfo.value, "violations", [])
    assert [violation.message for violation in violations] == ["consumer → pkg → database"]


def test_must_not_depend_on_ignores_the_sources_own_package(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("import database\n", encoding="utf-8")
    (pkg / "a.py").write_text("from . import b\n", encoding="utf-8")
    (pkg / "b.py").write_text("thing = object()\n", encoding="utf-8")
    (tmp_path / "database.py").write_text("", encoding="utf-8")
    (tmp_path / "consumer.py").write_text("import pkg.b\n", encoding="utf-8")

    load_project(tmp_path, no_cache=True, packages=["pkg", "database", "consumer"])

    # pkg.a reaches pkg only because pkg contains it, which the docs exclude:
    # a module does not inherit the initializer of its own package.
    imports("pkg.a").must_not_depend_on("database")

    # The initializer still counts for a module outside the package.
    with pytest.raises(AssertionError) as excinfo:
        imports("consumer").must_not_depend_on("database")

    assert [violation.message for violation in excinfo.value.violations] == [
        "consumer → pkg → database"
    ]

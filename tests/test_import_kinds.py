"""Tests for import kinds (runtime, lazy, TYPE_CHECKING) and per-site import records."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype
from archetype.analysis.cache import compute_file_signatures
from archetype.analysis.imports import (
    IMPORT_KIND_LAZY,
    IMPORT_KIND_RUNTIME,
    IMPORT_KIND_TYPE_CHECKING,
    build_import_graph,
    without_type_checking_imports,
)
from archetype.analysis.models import ArchitectureViolation, ImportSite, Violation
from archetype.check import cli
from archetype.config import load_check_config
from archetype.dsl.query import imports, load_project
from archetype.project import Project, set_default_project
from archetype.rule import registry
from archetype.rules import no_cycles


@pytest.fixture(autouse=True)
def isolated_global_state():
    set_default_project(None)
    registry.clear()
    yield
    set_default_project(None)
    registry.clear()


def _write_package(root: Path, files: dict[str, str]) -> Path:
    package = root / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for name, source in files.items():
        (package / f"{name}.py").write_text(source, encoding="utf-8")
    return root


def _kinds(graph, source: str, target: str) -> list[tuple[int, str]]:
    return [(site["line"], site["kind"]) for site in graph.edges[source, target]["sites"]]


def test_graph_classifies_runtime_lazy_and_type_checking_imports(tmp_path: Path) -> None:
    _write_package(
        tmp_path,
        {
            "consumer": "\n".join(
                [
                    "from typing import TYPE_CHECKING",
                    "import typing",
                    "from pkg import runtime_dep",
                    "",
                    "if TYPE_CHECKING:",
                    "    from pkg import typed_dep",
                    "",
                    "if typing.TYPE_CHECKING:",
                    "    from pkg import qualified_typed_dep",
                    "else:",
                    "    from pkg import else_dep",
                    "",
                    "def handler():",
                    "    from pkg import lazy_dep",
                    "",
                    "class Service:",
                    "    from pkg import class_body_dep",
                    "",
                    "    async def run(self):",
                    "        import pkg.method_dep",
                    "",
                ]
            ),
            "runtime_dep": "",
            "typed_dep": "",
            "qualified_typed_dep": "",
            "else_dep": "",
            "lazy_dep": "",
            "class_body_dep": "",
            "method_dep": "",
        },
    )

    graph = build_import_graph(tmp_path)

    expected = {
        "pkg.runtime_dep": IMPORT_KIND_RUNTIME,
        "pkg.typed_dep": IMPORT_KIND_TYPE_CHECKING,
        "pkg.qualified_typed_dep": IMPORT_KIND_TYPE_CHECKING,
        "pkg.else_dep": IMPORT_KIND_RUNTIME,
        "pkg.lazy_dep": IMPORT_KIND_LAZY,
        "pkg.class_body_dep": IMPORT_KIND_RUNTIME,
        "pkg.method_dep": IMPORT_KIND_LAZY,
    }
    for target, kind in expected.items():
        assert graph.edges["pkg.consumer", target]["kind"] == kind, target


def test_type_checking_block_inside_a_function_is_type_checking(tmp_path: Path) -> None:
    _write_package(
        tmp_path,
        {
            "consumer": (
                "from typing import TYPE_CHECKING\n"
                "def handler():\n"
                "    if TYPE_CHECKING:\n"
                "        from pkg import dep\n"
            ),
            "dep": "",
        },
    )

    graph = build_import_graph(tmp_path)

    assert graph.edges["pkg.consumer", "pkg.dep"]["kind"] == IMPORT_KIND_TYPE_CHECKING


def test_graph_records_every_import_site_in_source_order(tmp_path: Path) -> None:
    _write_package(
        tmp_path,
        {
            "consumer": "\n".join(
                [
                    "from typing import TYPE_CHECKING",
                    "if TYPE_CHECKING:",
                    "    from pkg import db",
                    "",
                    "def load():",
                    "    from pkg import db",
                    "",
                    "from pkg import db",
                    "import pkg.db, pkg.db",
                    "",
                ]
            ),
            "db": "",
        },
    )

    graph = build_import_graph(tmp_path)
    edge = graph.edges["pkg.consumer", "pkg.db"]

    assert _kinds(graph, "pkg.consumer", "pkg.db") == [
        (3, IMPORT_KIND_TYPE_CHECKING),
        (6, IMPORT_KIND_LAZY),
        (8, IMPORT_KIND_RUNTIME),
        (9, IMPORT_KIND_RUNTIME),
    ]
    # The edge is as strong as its strongest site, and points at that site.
    assert edge["kind"] == IMPORT_KIND_RUNTIME
    assert edge["line"] == 8
    assert Path(edge["file"]).name == "consumer.py"


def test_without_type_checking_imports_drops_type_only_edges(tmp_path: Path) -> None:
    _write_package(
        tmp_path,
        {
            "consumer": "\n".join(
                [
                    "from typing import TYPE_CHECKING",
                    "if TYPE_CHECKING:",
                    "    from pkg import typed_only",
                    "    from pkg import mixed",
                    "",
                    "def load():",
                    "    from pkg import mixed",
                    "",
                ]
            ),
            "typed_only": "",
            "mixed": "",
        },
    )

    full_graph = build_import_graph(tmp_path)
    runtime_graph = without_type_checking_imports(full_graph)

    assert full_graph.has_edge("pkg.consumer", "pkg.typed_only")
    assert not runtime_graph.has_edge("pkg.consumer", "pkg.typed_only")
    assert runtime_graph.has_node("pkg.typed_only")
    assert _kinds(runtime_graph, "pkg.consumer", "pkg.mixed") == [(7, IMPORT_KIND_LAZY)]
    assert runtime_graph.edges["pkg.consumer", "pkg.mixed"]["kind"] == IMPORT_KIND_LAZY
    assert runtime_graph.edges["pkg.consumer", "pkg.mixed"]["line"] == 7
    # The original graph is left untouched.
    assert len(full_graph.edges["pkg.consumer", "pkg.mixed"]["sites"]) == 2


def _typed_cycle_project(root: Path) -> Path:
    """`pkg.a` imports `pkg.b` at runtime; `pkg.b` imports `pkg.a` only for type hints."""
    return _write_package(
        root,
        {
            "a": "from pkg import b\n",
            "b": (
                "from __future__ import annotations\n"
                "from typing import TYPE_CHECKING\n"
                "if TYPE_CHECKING:\n"
                "    from pkg import a\n"
            ),
        },
    )


def test_project_leaves_out_type_checking_imports_by_default(tmp_path: Path) -> None:
    root = _typed_cycle_project(tmp_path)

    project = Project.load(root, use_cache=False)

    assert project.imports_of("pkg.b") == []
    assert project.import_sites("pkg.b", "pkg.a") == []


def test_project_can_include_type_checking_imports(tmp_path: Path) -> None:
    root = _typed_cycle_project(tmp_path)

    project = Project.load(root, use_cache=False, include_type_checking=True)

    assert project.imports_of("pkg.b") == ["pkg.a"]
    [site] = project.import_sites("pkg.b", "pkg.a")
    assert site == ImportSite(
        file=(root / "pkg" / "b.py").resolve(), line=4, kind=IMPORT_KIND_TYPE_CHECKING
    )


def test_cycle_through_a_type_checking_import_is_not_reported(tmp_path: Path) -> None:
    root = _typed_cycle_project(tmp_path)

    load_project(root, no_cache=True)
    no_cycles()

    load_project(root, no_cache=True, include_type_checking=True)
    with pytest.raises(ArchitectureViolation):
        no_cycles()


def test_lazy_imports_still_count_as_dependencies(tmp_path: Path) -> None:
    root = _write_package(
        tmp_path,
        {"api": "def handler():\n    from pkg import db\n", "db": ""},
    )
    load_project(root, no_cache=True)

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.api").must_not_import("pkg.db")

    [violation] = exc_info.value.violations
    assert violation.line == 2


def test_edge_rules_report_one_violation_per_import_site(tmp_path: Path) -> None:
    root = _write_package(
        tmp_path,
        {
            "api": "\n".join(
                [
                    "from pkg import db",
                    "",
                    "def handler():",
                    "    from pkg import db",
                    "",
                    "def other():",
                    "    import pkg.db",
                    "",
                ]
            ),
            "db": "",
        },
    )
    load_project(root, no_cache=True)

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.api").must_not_import("pkg.db")

    assert [violation.line for violation in exc_info.value.violations] == [1, 4, 7]
    assert "3 import(s)" in str(exc_info.value)


def test_config_option_includes_type_checking_imports(tmp_path: Path) -> None:
    root = _typed_cycle_project(tmp_path)
    (root / "architecture.py").write_text(
        "from archetype import rule\n"
        "from archetype.rules import no_cycles\n"
        "\n"
        "@rule('no-cycles')\n"
        "def check_cycles() -> None:\n"
        "    no_cycles()\n",
        encoding="utf-8",
    )

    assert archetype.run(root, use_cache=False).passed
    assert not archetype.run(root, use_cache=False, include_type_checking=True).passed

    (root / "archetype.toml").write_text("include_type_checking_imports = true\n", encoding="utf-8")
    assert load_check_config(root).include_type_checking_imports is True
    assert not archetype.run(root, use_cache=False).passed

    result = CliRunner().invoke(cli, ["check", str(root), "--no-cache"])
    assert result.exit_code != 0


def test_config_option_must_be_a_boolean(tmp_path: Path) -> None:
    (tmp_path / "archetype.toml").write_text(
        'include_type_checking_imports = "yes"\n', encoding="utf-8"
    )

    with pytest.raises(ValueError, match="include_type_checking_imports"):
        load_check_config(tmp_path)


def test_cache_signatures_carry_the_graph_format(tmp_path: Path) -> None:
    # Caches written before import sites were recorded lack this key, so their
    # signatures never match and the graph is rebuilt.
    signatures = compute_file_signatures(tmp_path)

    assert "__archetype_graph_format__" in signatures


def test_graph_command_exports_import_kinds(tmp_path: Path) -> None:
    root = _typed_cycle_project(tmp_path)
    runner = CliRunner()

    json_result = runner.invoke(cli, ["graph", str(root), "--format", "json"])
    mermaid_result = runner.invoke(cli, ["graph", str(root), "--format", "mermaid"])

    assert json_result.exit_code == 0
    edges = {
        (edge["source"], edge["target"]): edge
        for edge in json.loads(json_result.output)["edges"]
    }
    typed_edge = edges["pkg.b", "pkg.a"]
    assert typed_edge["kind"] == IMPORT_KIND_TYPE_CHECKING
    assert [(site["line"], site["kind"]) for site in typed_edge["sites"]] == [
        (4, IMPORT_KIND_TYPE_CHECKING)
    ]
    assert edges["pkg.a", "pkg.b"]["kind"] == IMPORT_KIND_RUNTIME

    assert mermaid_result.exit_code == 0
    assert "m_pkg_b -.-> m_pkg_a" in mermaid_result.output
    assert "m_pkg_a --> m_pkg_b" in mermaid_result.output


LAZY_RULES = """
from archetype import Violation, current_project, imports, rule
from archetype.rules import no_cycles


@rule("direct")
def direct():
    imports("pkg.api").must_not_import("pkg.db")


@rule("external")
def external():
    imports("pkg.api").must_not_import("flask")


@rule("chain")
def chain():
    imports("pkg.web").must_not_depend_on("pkg.db")


@rule("cycle")
def cycle():
    no_cycles("pkg.loop_*")


@rule("custom")
def custom():
    file, line = current_project().import_location("pkg.web", "pkg.api")
    return [Violation(module="pkg.web", file=file, line=line, message="no", target="pkg.api")]


@rule("whole-module")
def whole_module():
    imports("pkg.db").fan_in_at_most(0)
"""


def _lazy_project(root: Path) -> Path:
    _write_package(
        root,
        {
            "api": "import pkg.db\n\ndef f():\n    import pkg.db\n    from flask import g\n",
            "db": "",
            "web": "def f():\n    from pkg import api\n",
            "loop_a": "def f():\n    from pkg import loop_b\n",
            "loop_b": "from pkg import loop_a\n",
        },
    )
    (root / "architecture.py").write_text(LAZY_RULES, encoding="utf-8")
    return root


@pytest.mark.parametrize("workers", ["1", "4"])
def test_json_report_gives_the_kind_of_each_violating_import(
    tmp_path: Path, workers: str
) -> None:
    root = _lazy_project(tmp_path)

    result = CliRunner().invoke(
        cli, ["check", str(root), "--no-cache", "--format", "json", "--workers", workers]
    )

    found = {
        rule["name"]: [(v["line"], v["import_kind"]) for v in rule["violations"]]
        for rule in json.loads(result.output)["rules"]
    }
    assert found == {
        "direct": [(1, "runtime"), (4, "lazy")],
        "external": [(5, "lazy")],
        "chain": [(2, "lazy")],
        "cycle": [(2, "lazy")],
        "custom": [(2, "lazy")],
        "whole-module": [(0, None)],
    }


def test_terminal_report_marks_only_imports_inside_functions(tmp_path: Path) -> None:
    root = _lazy_project(tmp_path)

    # The second run reads the import graph from the cache.
    for _ in range(2):
        result = CliRunner().invoke(cli, ["check", str(root)])

        lines = [line.strip() for line in result.output.splitlines()]
        assert lines[lines.index("- pkg/api.py:1") + 1] == "imports pkg.db"
        assert lines[lines.index("- pkg/api.py:4") + 1] == "imports pkg.db (inside a function)"
        assert "imports flask (inside a function)" in lines
        assert "imports pkg.api (inside a function)" in lines
        # Long lines wrap at the terminal width.
        unwrapped = " ".join(result.output.split())
        assert unwrapped.count("(inside a function)") == 3
        assert unwrapped.count("(first import is inside a function)") == 2


def test_moving_an_import_into_a_function_keeps_it_in_the_baseline(tmp_path: Path) -> None:
    root = _write_package(tmp_path, {"api": "from pkg import db\n", "db": ""})
    (root / "architecture.py").write_text(
        "from archetype import imports, rule\n\n"
        "@rule('direct')\n"
        "def direct():\n"
        "    imports('pkg.api').must_not_import('pkg.db')\n",
        encoding="utf-8",
    )
    runner = CliRunner()
    baseline = root / "baseline.json"
    args = ["check", str(root), "--no-cache"]
    runner.invoke(cli, [*args, "--write-baseline", str(baseline)])
    assert "kind" not in baseline.read_text(encoding="utf-8")
    assert runner.invoke(cli, args).exit_code == 1

    (root / "pkg" / "api.py").write_text("def f():\n    from pkg import db\n", encoding="utf-8")
    result = runner.invoke(cli, [*args, "--baseline", str(baseline)])

    assert result.exit_code == 0, result.output


def test_a_kind_set_by_the_rule_is_kept(tmp_path: Path) -> None:
    root = _write_package(tmp_path, {"api": "from pkg import db\n", "db": ""})

    def check() -> list[Violation]:
        file, line = archetype.current_project().import_location("pkg.api", "pkg.db")
        return [Violation("pkg.api", file, line, "no", target="pkg.db", import_kind="lazy")]

    registry.register(check)
    [result] = registry.run_all(project=Project.load(root, use_cache=False))

    assert [violation.import_kind for violation in result.violations] == ["lazy"]

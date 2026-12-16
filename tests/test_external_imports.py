"""Rules that target standard library and third-party packages (#127)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.analysis.imports import build_import_graph, external_imports
from archetype.analysis.models import ArchitectureViolation
from archetype.check import cli
from archetype.dsl.query import (
    clear_pattern_diagnostics,
    get_pattern_diagnostics,
    imports,
    load_project,
)
from archetype.project import Project, set_default_project
from archetype.rule import registry
from archetype.rules import no_cycles


@pytest.fixture(autouse=True)
def isolated_global_state():
    set_default_project(None)
    registry.clear()
    clear_pattern_diagnostics()
    yield
    set_default_project(None)
    registry.clear()
    clear_pattern_diagnostics()


def _write_package(root: Path, files: dict[str, str]) -> Path:
    for name, source in files.items():
        path = root / "pkg" / Path(*name.split(".")).with_suffix(".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    for directory in [root / "pkg", *(root / "pkg").rglob("*")]:
        if directory.is_dir() and not (directory / "__init__.py").exists():
            (directory / "__init__.py").write_text("", encoding="utf-8")
    return root


def _clean_architecture(root: Path) -> Path:
    return _write_package(
        root,
        {
            "domain.order": "import dataclasses\nfrom pkg.infra import repo\n",
            "domain.money": "from decimal import Decimal\nimport pydantic\n",
            "infra.repo": "from sqlalchemy.orm import Session\nimport os.path\n",
            "api": "import fastapi\nfrom pkg.domain import order\n",
        },
    )


def test_graph_records_external_imports_outside_the_nodes(tmp_path: Path) -> None:
    root = _write_package(
        tmp_path,
        {
            "app": "\n".join(
                [
                    "from __future__ import annotations",
                    "import os, os.path",
                    "from sqlalchemy.orm import Session",
                    "from . import util",
                    "import pkg.missing",
                    "",
                ]
            ),
            "util": "",
        },
    )

    graph = build_import_graph(root)

    assert set(external_imports(graph)["pkg.app"]) == {"os", "os.path", "sqlalchemy.orm"}
    assert "sqlalchemy.orm" not in graph.nodes
    assert "os" not in graph.nodes
    assert graph.has_edge("pkg.app", "pkg.util")
    site = external_imports(graph)["pkg.app"]["sqlalchemy.orm"]
    assert (site["line"], site["kind"]) == (3, "runtime")


def test_type_checking_external_imports_are_left_out_by_default(tmp_path: Path) -> None:
    root = _write_package(
        tmp_path,
        {
            "app": "\n".join(
                [
                    "from typing import TYPE_CHECKING",
                    "if TYPE_CHECKING:",
                    "    import sqlalchemy",
                    "",
                ]
            ),
        },
    )

    assert Project.load(root, use_cache=False).external_imports_of("pkg.app") == ["typing"]
    assert Project.load(
        root, use_cache=False, include_type_checking=True
    ).external_imports_of("pkg.app") == ["sqlalchemy", "typing"]


def test_must_not_import_reports_a_third_party_import(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.infra").must_not_import("sqlalchemy")

    [violation] = exc_info.value.violations
    assert violation.module == "pkg.infra.repo"
    assert violation.target == "sqlalchemy.orm"
    assert violation.line == 1
    assert violation.file.name == "repo.py"
    assert get_pattern_diagnostics() == []


def test_must_not_import_passes_without_diagnostic_when_nothing_imports_it(
    tmp_path: Path,
) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    imports("pkg.domain").must_not_import("sqlalchemy")
    imports("pkg.domain").must_not_import("json")
    imports("pkg").must_not_import("networkx")

    assert get_pattern_diagnostics() == []


def test_unknown_target_still_gets_a_diagnostic(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    imports("pkg.domain").must_not_import("sqlalchmy")
    imports("pkg.domain").must_not_import("pkg.infrastructure")

    diagnostics = get_pattern_diagnostics()
    assert len(diagnostics) == 2
    assert "Target pattern 'sqlalchmy' matched 0 modules" in diagnostics[0]
    assert "sqlalchemy.orm" in diagnostics[0]
    assert "Target pattern 'pkg.infrastructure' matched 0 modules" in diagnostics[1]


def test_must_not_depend_on_follows_local_imports_to_a_third_party_one(
    tmp_path: Path,
) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.domain").must_not_depend_on("sqlalchemy")

    [violation] = exc_info.value.violations
    assert violation.module == "pkg.domain.order"
    assert violation.message == "pkg.domain.order → pkg.infra.repo → sqlalchemy.orm"
    assert violation.file.name == "order.py"
    assert violation.line == 2
    assert {path.name for path in violation.edge_files} == {"order.py", "repo.py"}


def test_must_not_depend_on_reports_a_direct_third_party_import(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.domain.money").must_not_depend_on("pydantic")

    [violation] = exc_info.value.violations
    assert violation.message == "pkg.domain.money → pydantic"
    assert (violation.file.name, violation.line) == ("money.py", 2)


def test_must_only_import_from_ignores_external_imports_by_default(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    imports("pkg.domain.money").must_only_import_from("pkg.domain")


def test_allow_external_lists_the_allowed_packages(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    imports("pkg.domain.money").must_only_import_from(
        "pkg.domain", allow_external=["stdlib", "pydantic"]
    )

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.domain.money").must_only_import_from(
            "pkg.domain", allow_external=["stdlib"]
        )

    [violation] = exc_info.value.violations
    assert violation.target == "pydantic"
    assert "imports external module 'pydantic'" in violation.message
    assert exc_info.value.violation_context[-1] == (
        "Allowed external imports for 'pkg.domain.money': stdlib."
    )


def test_allow_external_empty_list_allows_nothing_external(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    with pytest.raises(ArchitectureViolation) as exc_info:
        imports("pkg.infra").must_only_import_from("pkg.infra", allow_external=[])

    assert sorted(v.target for v in exc_info.value.violations) == [
        "os.path",
        "sqlalchemy.orm",
    ]


def test_allow_external_matches_subpackages(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    imports("pkg.infra").must_only_import_from(
        "pkg.infra", allow_external=["sqlalchemy", "os"]
    )


def test_allow_external_must_be_a_list(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    with pytest.raises(TypeError, match=r"allow_external=\['stdlib'\]"):
        imports("pkg.domain").must_only_import_from(
            "pkg.domain",
            allow_external="stdlib",  # type: ignore[arg-type]
        )


def test_local_only_checks_ignore_external_imports(tmp_path: Path) -> None:
    load_project(_clean_architecture(tmp_path), no_cache=True)

    no_cycles()
    imports("pkg.infra.repo").fan_out_at_most(0)
    imports("pkg").max_depth(3)


def test_cached_graph_keeps_external_imports(tmp_path: Path) -> None:
    root = _clean_architecture(tmp_path)

    first = Project.load(root)
    second = Project.load(root)

    assert first.external_imports_of("pkg.infra.repo") == ["os.path", "sqlalchemy.orm"]
    assert second.external_imports_of("pkg.infra.repo") == ["os.path", "sqlalchemy.orm"]


def test_cli_reports_a_third_party_violation(tmp_path: Path) -> None:
    root = _clean_architecture(tmp_path)
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-without-sqlalchemy')",
                "def _rule() -> None:",
                "    imports('pkg.api').must_not_depend_on('sqlalchemy')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(root), "--format", "json", "--no-cache"])

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    [rule_result] = payload["rules"]
    [violation] = rule_result["violations"]
    assert violation["target"] == "sqlalchemy.orm"
    assert violation["message"] == (
        "pkg.api → pkg.domain.order → pkg.infra.repo → sqlalchemy.orm"
    )

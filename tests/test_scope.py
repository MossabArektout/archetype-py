"""Tests for the resolved analysis scope (issue #131)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.analysis.imports import build_import_graph
from archetype.analysis.pattern import suggest_patterns
from archetype.check import cli
from archetype.config import (
    detect_packages_from_pyproject,
    load_check_config,
    resolve_packages,
)
from archetype.project import Project


def _flat_project(tmp_path: Path, *, pyproject: str | None = None) -> Path:
    root = tmp_path / "project"
    (root / "myapp").mkdir(parents=True)
    (root / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (root / "myapp" / "api.py").write_text("from myapp import db\n", encoding="utf-8")
    (root / "myapp" / "db.py").write_text("", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_api.py").write_text(
        "from myapp import api\n", encoding="utf-8"
    )
    (root / "architecture.py").write_text("from myapp import api\n", encoding="utf-8")
    (root / "setup.py").write_text("from myapp import api\n", encoding="utf-8")
    (root / "conftest.py").write_text("", encoding="utf-8")
    (root / "noxfile.py").write_text("", encoding="utf-8")
    if pyproject is not None:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return root


def test_root_scripts_and_tests_are_not_modules_by_default(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)

    assert resolve_packages(root) == ["myapp"]
    assert set(build_import_graph(root).nodes) == {"myapp", "myapp.api", "myapp.db"}


def test_architecture_py_is_never_a_module(tmp_path: Path) -> None:
    root = _flat_project(
        tmp_path,
        pyproject='[tool.archetype]\npackages = ["myapp", "tests", "architecture"]\n',
    )

    graph = build_import_graph(root)

    assert "architecture" not in graph.nodes
    assert "tests.test_api" in graph.nodes


def test_only_the_root_architecture_py_is_skipped(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)
    (root / "myapp" / "architecture.py").write_text("", encoding="utf-8")

    graph = build_import_graph(root)

    assert "myapp.architecture" in graph.nodes
    assert "architecture" not in graph.nodes


def test_flat_layout_keeps_top_level_modules(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "models").mkdir(parents=True)
    (root / "models" / "user.py").write_text("", encoding="utf-8")
    (root / "app.py").write_text("from models import user\n", encoding="utf-8")
    (root / "setup.py").write_text("", encoding="utf-8")

    graph = build_import_graph(root)

    assert {"app", "models.user"} <= set(graph.nodes)
    assert "setup" not in graph.nodes
    assert graph.has_edge("app", "models.user")


def test_namespace_packages_are_scanned(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "acme" / "billing").mkdir(parents=True)
    (root / "acme" / "billing" / "api.py").write_text("", encoding="utf-8")

    graph = build_import_graph(root)

    assert "acme.billing.api" in graph.nodes


def test_template_folders_are_not_in_the_detected_scope(tmp_path: Path) -> None:
    for folder in ("shop", "{{ cookiecutter.repo_name }}"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "__init__.py").write_text("", encoding="utf-8")

    assert resolve_packages(tmp_path, []) == ["shop"]


def test_configured_packages_are_parsed(tmp_path: Path) -> None:
    root = _flat_project(
        tmp_path,
        pyproject='[tool.archetype]\npackages = ["myapp", "tests"]\n',
    )

    assert load_check_config(root).packages == ["myapp", "tests"]
    assert resolve_packages(root) == ["myapp", "tests"]


def test_invalid_packages_value_is_reported(tmp_path: Path) -> None:
    root = _flat_project(tmp_path, pyproject="[tool.archetype]\npackages = 3\n")

    with pytest.raises(ValueError, match="'packages'"):
        load_check_config(root)


@pytest.mark.parametrize(
    ("pyproject", "expected"),
    [
        (
            '[tool.hatch.build.targets.wheel]\npackages = ["src/myapp"]\n',
            ["myapp"],
        ),
        ('[tool.hatch.build]\npackages = ["myapp"]\n', ["myapp"]),
        (
            '[tool.hatch.build.targets.wheel]\npackages = ["lib/myapp"]\n',
            ["myapp"],
        ),
        ('[tool.setuptools]\npackages = ["myapp"]\n', ["myapp"]),
        (
            '[tool.setuptools.packages.find]\nwhere = ["src"]\ninclude = ["myapp*"]\n',
            ["myapp"],
        ),
        ('[tool.poetry]\npackages = [{ include = "myapp" }]\n', ["myapp"]),
        ('[tool.poetry]\npackages = [{ include = "app/**/*.py" }]\n', ["app"]),
        ('[tool.poetry]\npackages = [{ include = "src/app/**/*.py" }]\n', ["app"]),
        ('[tool.poetry]\npackages = [{ include = "**/*.py" }]\n', []),
        ('[tool.uv.build-backend]\nmodule-name = "myapp"\n', ["myapp"]),
        ('[tool.setuptools.packages.find]\nwhere = ["src"]\n', []),
        ('[tool.uv]\npackages = ["myapp"]\n', []),
    ],
)
def test_packages_detected_from_build_config(
    tmp_path: Path, pyproject: str, expected: list[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")

    assert detect_packages_from_pyproject(tmp_path) == expected
    assert resolve_packages(tmp_path) == expected


def test_root_scripts_do_not_appear_in_suggestions(tmp_path: Path) -> None:
    graph = build_import_graph(_flat_project(tmp_path))
    nodes = list(graph.nodes)

    assert "architecture" not in nodes
    assert "architecture" not in suggest_patterns("architectur", nodes)


def test_hatch_lib_layout_keeps_the_package_modules(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "lib" / "myapp").mkdir(parents=True)
    (root / "lib" / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (root / "lib" / "myapp" / "api.py").write_text(
        "from myapp import db\n", encoding="utf-8"
    )
    (root / "lib" / "myapp" / "db.py").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[tool.hatch.build.targets.wheel]\npackages = ["lib/myapp"]\n',
        encoding="utf-8",
    )

    assert resolve_packages(root) == ["myapp"]
    graph = build_import_graph(root)

    assert set(graph.nodes) == {"myapp", "myapp.api", "myapp.db"}
    assert graph.has_edge("myapp.api", "myapp.db")


def test_poetry_file_glob_include_discovers_package_modules(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app" / "a.py").write_text("from app import b\n", encoding="utf-8")
    (root / "app" / "b.py").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[tool.poetry]\nname = "app"\npackages = [{ include = "app/**/*.py" }]\n',
        encoding="utf-8",
    )

    assert resolve_packages(root) == ["app"]
    graph = build_import_graph(root)
    assert set(graph.nodes) == {"app", "app.a", "app.b"}


def test_poetry_root_glob_leaves_scope_unrestricted(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app" / "a.py").write_text("from app import b\n", encoding="utf-8")
    (root / "app" / "b.py").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[tool.poetry]\nname = "app"\npackages = [{ include = "**/*.py" }]\n',
        encoding="utf-8",
    )

    assert resolve_packages(root) == []
    graph = build_import_graph(root)
    assert set(graph.nodes) == {"app", "app.a", "app.b"}
    assert graph.has_edge("app.a", "app.b")


def test_setuptools_find_without_include_scans_namespace_packages(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    (root / "src" / "acme" / "pkg").mkdir(parents=True)
    (root / "src" / "acme" / "pkg" / "api.py").write_text("", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[tool.setuptools.packages.find]\nwhere = ["src"]\n', encoding="utf-8"
    )

    assert resolve_packages(root) == []
    assert "acme.pkg.api" in build_import_graph(root).nodes


def test_resolve_packages_without_configured_packages_does_not_reload_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _flat_project(
        tmp_path,
        pyproject='[tool.archetype]\npackages = ["myapp", "tests"]\n',
    )

    def _boom(_root: Path) -> None:
        raise AssertionError("config must not be reloaded")

    monkeypatch.setattr("archetype.config.load_check_config", _boom)

    assert resolve_packages(root, []) == ["myapp"]


def test_rule_targeting_excluded_tests_warns_instead_of_passing_silently(
    tmp_path: Path,
) -> None:
    root = _flat_project(tmp_path)
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('tests-rule')",
                "def _rule() -> None:",
                "    imports('tests.**').must_not_import('myapp.api')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(root)])

    assert result.exit_code == 0, result.output
    assert "tests-rule" in result.output
    assert "Source pattern 'tests.**' matched 0 modules." in result.output


def test_custom_check_with_unmatched_modules_pattern_warns(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import current_project, rule",
                "",
                "@rule('tests-custom')",
                "def _rule() -> None:",
                "    for _module in current_project().modules('tests.**'):",
                "        pass",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(root)])

    assert result.exit_code == 0, result.output
    assert "Module pattern 'tests.**' matched 0 modules." in result.output


def test_doctor_reports_top_level_modules_left_out_of_scope(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "models").mkdir(parents=True)
    (root / "models" / "__init__.py").write_text("", encoding="utf-8")
    (root / "models" / "user.py").write_text("", encoding="utf-8")
    (root / "app.py").write_text("from models import user\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[tool.hatch.build]\npackages = ["models"]\n', encoding="utf-8"
    )

    result = CliRunner().invoke(cli, ["doctor", str(root)])

    assert result.exit_code == 0, result.output
    assert "Scope: models" in result.output
    assert "Left out of scope: app.py" in result.output


def test_doctor_prints_resolved_scope(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)
    result = CliRunner().invoke(cli, ["doctor", str(root)])

    assert result.exit_code == 0, result.output
    assert "Scope: myapp" in result.output
    assert "Modules discovered: 3" in result.output


def test_doctor_prints_configured_scope(tmp_path: Path) -> None:
    root = _flat_project(
        tmp_path,
        pyproject='[tool.archetype]\npackages = ["myapp", "tests"]\n',
    )
    result = CliRunner().invoke(cli, ["doctor", str(root)])

    assert result.exit_code == 0, result.output
    assert "Scope: myapp, tests" in result.output


def test_src_architecture_py_is_a_real_module(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "src" / "myapp").mkdir(parents=True)
    (root / "src" / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "myapp" / "api.py").write_text(
        "from architecture import thing\n", encoding="utf-8"
    )
    (root / "src" / "architecture.py").write_text("thing = 1\n", encoding="utf-8")
    # The project-root rules file imports myapp; if it were graphed as the
    # ``architecture`` module instead of ``src/architecture.py``, the graph
    # would show that edge.
    (root / "architecture.py").write_text(
        "from myapp import api\n", encoding="utf-8"
    )

    graph = build_import_graph(root)

    assert "architecture" in graph.nodes
    assert graph.has_edge("myapp.api", "architecture")
    assert not graph.has_edge("architecture", "myapp.api")


def test_src_layout_architecture_module_is_checked_via_cli(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "src" / "myapp").mkdir(parents=True)
    (root / "src" / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "myapp" / "api.py").write_text(
        "from architecture import thing\n", encoding="utf-8"
    )
    (root / "src" / "architecture.py").write_text("thing = 1\n", encoding="utf-8")
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('no-architecture-import')",
                "def _rule() -> None:",
                "    imports('myapp.api').must_not_import('architecture')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(root)])

    assert result.exit_code == 1, result.output
    assert "imports architecture" in result.output


def test_src_layout_keeps_root_top_level_module(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "src" / "models").mkdir(parents=True)
    (root / "src" / "models" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "models" / "user.py").write_text("", encoding="utf-8")
    (root / "app.py").write_text("from models import user\n", encoding="utf-8")

    assert resolve_packages(root) == ["app", "models"]
    graph = build_import_graph(root)
    assert {"app", "models.user"} <= set(graph.nodes)
    assert graph.has_edge("app", "models.user")

    # The CLI analyzes a src layout from ``src/``; the root module that the
    # scope resolved must still be graphed there, not silently dropped.
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('app-must-not-import-user')",
                "def _rule() -> None:",
                "    imports('app').must_not_import('models.user')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    result = CliRunner().invoke(cli, ["check", str(root)])

    assert result.exit_code == 1, result.output
    assert "imports models.user" in result.output


def test_src_layout_naming_rule_scans_root_module(tmp_path: Path) -> None:
    root = tmp_path / "project"
    (root / "src" / "models").mkdir(parents=True)
    (root / "src" / "models" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app.py").write_text("class BadName:\n    pass\n", encoding="utf-8")
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule",
                "from archetype.rules import classes_in",
                "",
                "@rule('app-class-names')",
                "def _rule() -> None:",
                "    classes_in('app').all_match('Good.*')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(root)])

    assert result.exit_code == 1, result.output
    assert "BadName" in result.output


def test_changing_scope_invalidates_the_cached_graph(tmp_path: Path) -> None:
    root = _flat_project(tmp_path)

    first = Project.load(root)
    assert "tests.test_api" not in first.graph

    (root / "pyproject.toml").write_text(
        '[tool.archetype]\npackages = ["myapp", "tests"]\n', encoding="utf-8"
    )
    second = Project.load(root)
    assert "tests.test_api" in second.graph


def test_explicit_lib_prefixed_packages_strip_lib_prefix(tmp_path: Path) -> None:
    (tmp_path / "lib" / "myapp").mkdir(parents=True)
    (tmp_path / "lib" / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "lib" / "myapp" / "core.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype]\npackages = ["lib/myapp"]\n',
        encoding="utf-8",
    )

    cfg = load_check_config(tmp_path)
    assert cfg.packages == ["myapp"]
    graph = build_import_graph(tmp_path / "lib", packages=cfg.packages)
    assert "myapp.core" in graph.nodes

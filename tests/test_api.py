"""Tests for the instance-based Python API: archetype.run(), Project and custom checks."""

from __future__ import annotations

import json
import threading
import types
from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype
from archetype import (
    ArchitectureViolation,
    Project,
    Report,
    Violation,
    current_project,
    fail,
    imports,
    rule,
    using_project,
    warn,
)
from archetype.check import cli
from archetype.project import get_current_project, set_default_project
from archetype.rule import RuleRegistry, registry, using_registry


def _write_package(root: Path, name: str, modules: dict[str, str]) -> Path:
    package = root / name
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    for module_name, source in modules.items():
        (package / f"{module_name}.py").write_text(source, encoding="utf-8")
    return root


def _layered_project(root: Path, *, api_imports_db: bool) -> Path:
    """A small project; api imports db only when api_imports_db is True."""
    api_source = "from shop import services\n"
    if api_imports_db:
        api_source += "from shop import db\n"
    return _write_package(
        root,
        "shop",
        {
            "api": api_source,
            "services": "from shop import db\n",
            "db": "",
        },
    )


_API_MUST_NOT_IMPORT_DB = "\n".join(
    [
        "from archetype import imports, rule",
        "",
        "@rule('api-must-not-import-db')",
        "def api_must_not_import_db() -> None:",
        "    imports('shop.api').must_not_import('shop.db')",
        "",
    ]
)


@pytest.fixture(autouse=True)
def isolated_global_state():
    """Every test must leave the process-wide registry and default project as it found them."""
    set_default_project(None)
    registry.clear()
    yield
    set_default_project(None)
    registry.clear()


def test_run_returns_a_report_with_results_and_violations(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")

    report = archetype.run(project_root)

    assert isinstance(report, Report)
    assert not report.passed
    assert [result.name for result in report.failures] == ["api-must-not-import-db"]
    assert len(report) == 1
    [violation] = report.violations
    assert violation.module == "shop.api"
    assert Path(violation.file).name == "api.py"
    assert violation.line == 2
    assert report.project.project_root == project_root.resolve()
    assert "shop.db" in report.project.modules("shop")


def test_run_passes_when_no_rule_is_broken(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=False)
    (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")

    report = archetype.run(project_root)

    assert report.passed
    assert report.failures == []
    assert report.violations == []


def test_run_does_not_touch_process_wide_state(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")

    archetype.run(project_root)

    assert registry.rules == []
    assert get_current_project() is None
    with pytest.raises(RuntimeError, match="archetype check"):
        imports("shop.api")


def test_run_checks_two_projects_in_one_program_independently(tmp_path: Path) -> None:
    clean = _layered_project(tmp_path / "clean", api_imports_db=False)
    broken = _layered_project(tmp_path / "broken", api_imports_db=True)
    for project_root in (clean, broken):
        (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")

    clean_report = archetype.run(clean)
    broken_report = archetype.run(broken)
    clean_again = archetype.run(clean)

    assert clean_report.passed
    assert not broken_report.passed
    assert clean_again.passed


def test_run_checks_projects_concurrently_from_threads(tmp_path: Path) -> None:
    roots = {
        "clean": _layered_project(tmp_path / "clean", api_imports_db=False),
        "broken": _layered_project(tmp_path / "broken", api_imports_db=True),
    }
    for project_root in roots.values():
        (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")
    outcomes: dict[str, list[bool]] = {"clean": [], "broken": []}
    lock = threading.Lock()

    def check(name: str) -> None:
        for _ in range(5):
            passed = archetype.run(roots[name], use_cache=False).passed
            with lock:
                outcomes[name].append(passed)

    threads = [threading.Thread(target=check, args=(name,)) for name in (*roots, *roots)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert outcomes["clean"] == [True] * 10
    assert outcomes["broken"] == [False] * 10


def test_run_accepts_rule_functions_instead_of_architecture_py(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    rules = RuleRegistry()
    with using_registry(rules):

        @rule("api-must-not-import-db")
        def api_must_not_import_db() -> None:
            imports("shop.api").must_not_import("shop.db")

    assert not (project_root / "architecture.py").exists()
    report = archetype.run(project_root, rules=[api_must_not_import_db])

    assert [result.name for result in report.failures] == ["api-must-not-import-db"]


def test_run_accepts_a_module_of_rules(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    rules_module = types.ModuleType("shared_rules")
    with using_registry(RuleRegistry()):

        @rule("no-db-from-api")
        def no_db_from_api() -> None:
            imports("shop.api").must_not_import("shop.db")

    rules_module.no_db_from_api = no_db_from_api

    report = archetype.run(project_root, rules=rules_module)

    assert [result.name for result in report.failures] == ["no-db-from-api"]


def test_run_accepts_a_path_to_another_rules_file(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    rules_file = tmp_path / "other_rules.py"
    rules_file.write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")

    report = archetype.run(project_root, rules=rules_file)

    assert not report.passed


def test_run_raises_file_not_found_without_architecture_py(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=False)

    with pytest.raises(FileNotFoundError, match="architecture.py"):
        archetype.run(project_root)


def test_run_honors_rule_policies_from_archetype_toml(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")
    (project_root / "archetype.toml").write_text(
        '[rules."api-must-not-import-db"]\npolicy = "warning"\n',
        encoding="utf-8",
    )

    report = archetype.run(project_root)
    strict = archetype.run(project_root, policies={"api-must-not-import-db": "error"})
    ignoring_config = archetype.run(project_root, config=False)

    assert report.passed
    assert [result.name for result in report.warnings] == ["api-must-not-import-db"]
    assert not strict.passed
    assert not ignoring_config.passed


def test_run_matches_the_cli_json_output(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    (project_root / "architecture.py").write_text(_API_MUST_NOT_IMPORT_DB, encoding="utf-8")

    cli_result = CliRunner().invoke(cli, ["check", str(project_root), "--format", "json"])
    report = archetype.run(project_root)

    assert cli_result.exit_code == 1
    assert json.loads(cli_result.output) == json.loads(json.dumps(report.to_dict()))


def test_rule_errors_are_recorded_on_the_result_not_raised(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=False)

    def broken() -> None:
        raise KeyError("boom")

    broken._rule_name = "broken"  # type: ignore[attr-defined]

    report = archetype.run(project_root, rules=[broken])

    [result] = report.failures
    assert isinstance(result.error, KeyError)


# Custom checks ------------------------------------------------------------


def _no_module_imports_more_than(limit: int) -> list[Violation]:
    """A custom check written against the documented contract."""
    project = current_project()
    violations = []
    for module in project.modules("shop"):
        imported = project.imports_of(module)
        if len(imported) > limit:
            file, line = project.import_location(module, imported[0])
            violations.append(
                Violation(
                    module=module,
                    file=file,
                    line=line,
                    message=f"'{module}' imports {len(imported)} modules (limit {limit}).",
                )
            )
    return violations


def test_custom_check_can_return_violations(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    with using_registry(RuleRegistry()):

        @rule("small-fan-out")
        def small_fan_out() -> list[Violation]:
            return _no_module_imports_more_than(1)

    report = archetype.run(project_root, rules=[small_fan_out])

    [result] = report.failures
    assert [violation.module for violation in result.violations] == ["shop.api"]
    assert "limit 1" in result.violations[0].message


def test_custom_check_returning_no_violations_passes(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    with using_registry(RuleRegistry()):

        @rule("generous-fan-out")
        def generous_fan_out() -> list[Violation]:
            return _no_module_imports_more_than(5)

    assert archetype.run(project_root, rules=[generous_fan_out]).passed


def test_custom_check_can_call_fail_with_context(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    with using_registry(RuleRegistry()):

        @rule("via-fail")
        def via_fail() -> None:
            violations = _no_module_imports_more_than(1)
            if violations:
                fail(violations, "Fan-out too high.", context=["Limit is 1."])

    [result] = archetype.run(project_root, rules=[via_fail]).failures

    assert result.violation_context == ["Limit is 1."]
    assert len(result.violations) == 1


def test_custom_check_violations_respect_warn(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    with using_registry(RuleRegistry()):

        @rule("warn-fan-out")
        @warn
        def warn_fan_out() -> list[Violation]:
            return _no_module_imports_more_than(1)

    report = archetype.run(project_root, rules=[warn_fan_out])

    assert report.passed
    [result] = report.warnings
    assert len(result.violations) == 1


def test_builtin_rules_raise_architecture_violation() -> None:
    project = Project.load(Path(__file__).parent / "fixtures" / "simple_project", use_cache=False)

    with using_project(project):
        with pytest.raises(ArchitectureViolation) as excinfo:
            imports("simple_project.api").must_not_import("simple_project.db")

    assert isinstance(excinfo.value, AssertionError)
    assert excinfo.value.violations


def test_current_project_outside_a_check_raises() -> None:
    with pytest.raises(RuntimeError, match="archetype.run"):
        current_project()


def test_using_project_is_visible_to_rule_worker_threads(tmp_path: Path) -> None:
    project_root = _layered_project(tmp_path, api_imports_db=True)
    project = Project.load(project_root, use_cache=False)
    seen: list[Project | None] = []
    rules = RuleRegistry()
    with using_registry(rules):
        for index in range(4):

            @rule(f"record-{index}", timeout=5 if index % 2 else None)
            def record() -> None:
                seen.append(get_current_project())

    rules.run_all(workers=4, project=project)

    assert seen == [project] * 4
    assert get_current_project() is None


def test_project_helpers_describe_the_graph(tmp_path: Path) -> None:
    project = Project.load(_layered_project(tmp_path, api_imports_db=True), use_cache=False)

    assert project.imports_of("shop.api") == ["shop.db", "shop.services"]
    assert project.importers_of("shop.db") == ["shop.api", "shop.services"]
    assert project.imports_of("not.a.module") == []
    file, line = project.import_location("shop.api", "shop.db")
    assert (file.name, line) == ("api.py", 2)
    assert project.import_location("shop.db", "shop.api") == (Path("<unknown>"), 0)
    assert project.module_file("shop.db").name == "db.py"


def test_run_reports_architecture_syntax_error_in_src_layout(tmp_path: Path) -> None:
    # In a src layout the graph build only parses files under src/, so the
    # broken rules file is reported when run() loads it: same message as the
    # CLI, without the newer-Python hint given for project modules.
    package = tmp_path / "src" / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "architecture.py").write_text(
        "from archetype import rule\n\ndef r(:\n    pass\n",
        encoding="utf-8",
    )

    with pytest.raises(
        SyntaxError,
        match=r"architecture\.py has a syntax error on line 3, column 7: invalid syntax",
    ):
        archetype.run(tmp_path)


def test_load_project_still_sets_the_default_project() -> None:
    project = archetype.load_project(Path(__file__).parent / "fixtures" / "simple_project")

    assert get_current_project() is project
    with pytest.raises(AssertionError):
        imports("simple_project.api").must_not_import("simple_project.db")

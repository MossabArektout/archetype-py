"""Tests for the Archetype CLI."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.check import cli


def test_module_entry_point_help() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "archetype", "--help"],
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr
    assert "Usage:" in result.stdout
    assert "check" in result.stdout


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


def _make_project_copy(tmp_path: Path) -> Path:
    project_path = tmp_path / "project"
    shutil.copytree(_fixture_root() / "simple_project", project_path / "simple_project")
    return project_path


@pytest.mark.parametrize("modules", [("a", "b"), ("a", "b", "c", "d")])
@pytest.mark.parametrize("warned", [False, True])
def test_cli_shows_full_dependency_path(
    tmp_path: Path, modules: tuple[str, ...], warned: bool
) -> None:
    package = tmp_path / "myapp"
    package.mkdir()
    for index, module in enumerate(modules):
        source = f"import myapp.{modules[index + 1]}\n" if index + 1 < len(modules) else ""
        (package / f"{module}.py").write_text(source, encoding="utf-8")
    (tmp_path / "architecture.py").write_text(
        "from archetype import imports, rule, warn\n"
        "@rule('no-transitive-dependency')\n"
        + ("@warn\n" if warned else "")
        + "def check_dependencies():\n"
        + f"    imports('myapp.a').must_not_depend_on('myapp.{modules[-1]}')\n",
        encoding="utf-8",
    )
    (tmp_path / "CODEOWNERS").write_text("myapp/a.py @api-team\n", encoding="utf-8")
    runner = CliRunner()
    args = ["check", str(tmp_path), "--no-cache", "--quiet"]
    path = " → ".join(f"myapp.{module}" for module in modules)
    expected_exit = 0 if warned else 1

    text_result = runner.invoke(cli, args)

    assert text_result.exit_code == expected_exit
    assert path in text_result.output
    assert "myapp/a.py:1" in text_result.output
    assert "owner: @api-team" in text_result.output
    assert "<unknown>" not in text_result.output
    assert ("0 failed, 1 warned" if warned else "1 failed, 0 warned") in text_result.output

    json_result = runner.invoke(cli, [*args, "--format", "json"])
    assert json_result.exit_code == expected_exit
    violation = json.loads(json_result.output)["rules"][0]["violations"][0]
    assert violation == {
        "module": "myapp.a",
        "file": "myapp/a.py",
        "line": 1,
        # The module the chain reaches, not a guess from the message.
        "target": f"myapp.{modules[-1]}",
        "import_kind": "runtime",
        "message": path,
        "owners": ["@api-team"],
    }

    sarif_result = runner.invoke(cli, [*args, "--format", "sarif"])
    assert sarif_result.exit_code == expected_exit
    violation = json.loads(sarif_result.output)["runs"][0]["results"][0]
    assert violation["message"] == {"text": f"no-transitive-dependency: {path}"}
    assert violation["properties"]["target"] == f"myapp.{modules[-1]}"


def _write_quiet_mode_fixture(project_path: Path) -> None:
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import group, imports, rule, skip, warn",
                "",
                "@rule('pass-rule')",
                "def _pass_rule() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
                "@rule('fail-rule')",
                "def _fail_rule() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
                "@rule('warn-rule')",
                "@warn",
                "def _warn_rule() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
                "@rule('skipped-rule')",
                "@skip(reason='Deferred')",
                "def _skipped_rule() -> None:",
                "    raise AssertionError('must never execute')",
                "",
                "with group('All pass group'):",
                "    @rule('group-pass-rule')",
                "    def _group_pass_rule() -> None:",
                "        imports('simple_project.main').must_not_import('simple_project.db')",
                "",
                "with group('Warning group'):",
                "    @rule('group-warn-rule')",
                "    @warn",
                "    def _group_warn_rule() -> None:",
                "        imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_cli_version_option_prints_installed_version() -> None:
    from importlib.metadata import version

    runner = CliRunner()

    result = runner.invoke(cli, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"archetype, version {version('archetype-py')}"


def test_cli_exits_one_when_architecture_file_missing(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "architecture.py not found" in result.output
    assert str(project_path / "architecture.py") in result.output
    # The next step, with the path as it was typed.
    argument = f'"{project_path}"' if " " in str(project_path) else str(project_path)
    assert f"Create one with: archetype init {argument} --infer" in result.output
    assert f"or archetype init {argument} for a starter file." in result.output


def test_cli_exits_one_when_architecture_file_defines_no_rules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import rule\n", encoding="utf-8"
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "Warning: architecture.py defines no rules." in result.output


@pytest.mark.skipif(sys.version_info < (3, 12), reason="invalid escapes warn on Python 3.12+")
@pytest.mark.parametrize("action", ["always", "error"])
def test_cli_ignores_source_syntax_warnings(tmp_path: Path, action: str) -> None:
    package = tmp_path / "myapp"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "a.py").write_text(r'PATTERN = "\d+"' + "\n", encoding="utf-8")
    (tmp_path / "architecture.py").write_text(
        "from archetype import rule\n"
        "from archetype.rules import no_cycles\n\n"
        "@rule('no-cycles')\n"
        "def cycles():\n"
        "    no_cycles('myapp')\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable, "-W", f"{action}::SyntaxWarning", "-m", "archetype",
            "check", str(tmp_path), "--no-cache",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr
    assert "1 passed, 0 failed" in result.stdout
    assert "SyntaxWarning" not in result.stderr


def test_cli_reports_invalid_python_source_without_traceback(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    invalid_file = project_path / "simple_project" / "broken.py"
    invalid_file.write_text("def broken(:\n    pass\n", encoding="utf-8")
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule",
                "",
                "@rule('noop')",
                "def _noop() -> None:",
                "    return None",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "Error: failed to parse" in result.output
    assert str(invalid_file) in result.output
    assert "invalid syntax" in result.output
    assert "Traceback" not in result.output


def test_cli_reports_rules_file_syntax_error_without_version_hint(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import rule\n\ndef r(:\n    pass\n",
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert (
        "Error: architecture.py has a syntax error on line 3, column 7: invalid syntax"
        in result.output
    )
    assert "archetype reads code with the Python it runs on" not in result.output
    assert "newer Python" not in result.output
    assert "Traceback" not in result.output


def test_cli_reports_rules_file_syntax_error_in_src_layout(tmp_path: Path) -> None:
    package = tmp_path / "src" / "myapp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "core.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "architecture.py").write_text(
        "from archetype import rule\n\ndef r(:\n    pass\n",
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(tmp_path)])

    assert result.exit_code == 1
    assert (
        "Error: architecture.py has a syntax error on line 3, column 7: invalid syntax"
        in result.output
    )
    assert "Traceback" not in result.output


def test_cli_reports_syntax_error_in_imported_helper(tmp_path: Path) -> None:
    package = tmp_path / "src" / "myapp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype]\npackages = ["myapp"]\n',
        encoding="utf-8",
    )
    (tmp_path / "architecture.py").write_text("import broken_helper\n", encoding="utf-8")
    (tmp_path / "broken_helper.py").write_text("\n\n\ndef broken(:\n", encoding="utf-8")

    result = CliRunner().invoke(cli, ["check", str(tmp_path)])

    assert result.exit_code == 1
    assert "Error: failed to import architecture.py from" in result.output
    assert "broken_helper.py, line 4" in result.output
    assert "architecture.py has a syntax error" not in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Raised inside a function: the line of the raise, not of the call.
        (
            "def layers():\n    return {'api': 1}['db']\n\nLAYERS = layers()\n",
            "architecture.py (line 2): KeyError: 'db'",
        ),
        ("import not_installed_rule_pack\n", "(line 1): ModuleNotFoundError: No module named"),
        ("\n\nraise RuntimeError()\n", "architecture.py (line 3): RuntimeError\n"),
    ],
)
def test_cli_reports_where_and_what_architecture_py_raised(
    tmp_path: Path, source: str, expected: str
) -> None:
    """Regression: only the exception's message was shown, without type or line."""
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(source, encoding="utf-8")

    result = CliRunner().invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "Error: failed to import architecture.py from" in result.output
    assert expected in result.output
    assert "Traceback" not in result.output


def test_cli_reports_invalid_file_encoding_without_traceback(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    unreadable_file = project_path / "simple_project" / "bad_encoding.py"
    unreadable_file.write_bytes(b"\xff")
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule",
                "",
                "@rule('noop')",
                "def _noop() -> None:",
                "    return None",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "Error: failed to parse" in result.output
    assert str(unreadable_file) in result.output
    assert "line 1" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["doctor"],
        ["graph", "--format", "json"],
        ["init", "--infer", "--dry-run"],
    ],
)
def test_cli_commands_report_invalid_python_source_without_traceback(
    tmp_path: Path, args: list[str]
) -> None:
    project_path = _make_project_copy(tmp_path)
    invalid_file = project_path / "simple_project" / "broken.py"
    invalid_file.write_text("def broken(:\n    pass\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, [args[0], str(project_path), *args[1:]])

    assert result.exit_code == 1
    assert "Error: failed to parse" in result.output
    assert str(invalid_file) in result.output
    assert "Traceback" not in result.output


def test_cli_exits_zero_when_all_rules_pass(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('main-does-not-import-db')",
                "def _rule_main_not_db() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules." in result.output


def test_cli_exits_one_when_any_rule_fails(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules." in result.output


def test_cli_routes_violation_to_codeowners_owner(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    github_dir = project_path / ".github"
    github_dir.mkdir()
    (github_dir / "CODEOWNERS").write_text(
        "simple_project/api.py @acme/api-team\n", encoding="utf-8"
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "@acme/api-team" in result.output


def test_cli_prints_violation_messages_for_failing_rules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "✗ api-must-not-import-db" in result.output
    assert "simple_project/api.py:7" in result.output
    assert "imports simple_project.db" in result.output


def test_cli_warns_when_rule_pattern_matches_no_modules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('misspelled-source')",
                "def _rule_misspelled_source() -> None:",
                "    imports('simple_project.mian').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "⚠ misspelled-source" in result.output
    assert "Source pattern 'simple_project.mian' matched 0 modules." in result.output
    assert "simple_project.main" in result.output


def _write_misspelled_source_rule(project_path: Path) -> None:
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('misspelled-source')",
                "def _rule_misspelled_source() -> None:",
                "    imports('simple_project.mian').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_cli_strict_exits_one_when_rule_pattern_matches_no_modules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_misspelled_source_rule(project_path)
    runner = CliRunner()

    without_strict = runner.invoke(cli, ["check", str(project_path)])
    with_strict = runner.invoke(cli, ["check", str(project_path), "--strict"])

    assert without_strict.exit_code == 0
    assert with_strict.exit_code == 1
    assert "⚠ misspelled-source" in with_strict.output
    assert "Source pattern 'simple_project.mian' matched 0 modules." in with_strict.output
    assert "Summary: 0 passed, 0 failed, 1 warned, 0 skipped, 1 total rules." in with_strict.output


def test_cli_strict_exits_zero_when_all_rules_pass(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('main-does-not-import-db')",
                "def _rule_main_not_db() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--strict"])

    assert result.exit_code == 0
    assert "Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules." in result.output


def test_cli_strict_exits_one_when_warn_rule_has_violations(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, warn",
                "",
                "@rule('warn-only-rule')",
                "@warn",
                "def _warn_only_rule() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    without_strict = runner.invoke(cli, ["check", str(project_path)])
    with_strict = runner.invoke(cli, ["check", str(project_path), "--strict"])

    assert without_strict.exit_code == 0
    assert with_strict.exit_code == 1
    assert "⚠ warn-only-rule" in with_strict.output


def test_cli_strict_from_archetype_toml_exits_one_on_warning(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_misspelled_source_rule(project_path)
    (project_path / "archetype.toml").write_text("strict = true\n", encoding="utf-8")
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "⚠ misspelled-source" in result.output


def test_cli_strict_from_pyproject_check_table_exits_one_on_warning(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_misspelled_source_rule(project_path)
    (project_path / "pyproject.toml").write_text(
        "[tool.archetype.check]\nstrict = true\n",
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "⚠ misspelled-source" in result.output


def test_cli_no_strict_overrides_config_strict_true(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_misspelled_source_rule(project_path)
    (project_path / "archetype.toml").write_text("strict = true\n", encoding="utf-8")
    runner = CliRunner()

    from_config = runner.invoke(cli, ["check", str(project_path)])
    overridden = runner.invoke(cli, ["check", str(project_path), "--no-strict"])

    assert from_config.exit_code == 1
    assert overridden.exit_code == 0
    assert "⚠ misspelled-source" in overridden.output


def test_cli_strict_json_still_reports_warned_and_exits_one(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_misspelled_source_rule(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--strict", "--format", "json"])

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["summary"]["failed"] == 0
    assert payload["summary"]["warned"] == 1
    assert payload["rules"][0]["status"] == "warned"


def test_cli_shows_allowed_set_once_for_must_only_import_from(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-only-services')",
                "def _rule_api_only_services() -> None:",
                "    imports('simple_project.api').must_only_import_from('simple_project.services')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "Allowed imports for 'simple_project.api': simple_project.services." in result.output
    assert result.output.count(
        "Allowed imports for 'simple_project.api': simple_project.services."
    ) == 1
    assert "simple_project/api.py:7" in result.output
    assert "imports simple_project.db" in result.output
    assert "outside the allowed set" not in result.output


def test_cli_summary_reflects_passing_and_failing_counts(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('pass-rule')",
                "def _pass_rule() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
                "@rule('fail-rule')",
                "def _fail_rule() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "✓ pass-rule" in result.output
    assert "✗ fail-rule" in result.output
    assert "Summary: 1 passed, 1 failed, 0 warned, 0 skipped, 2 total rules." in result.output


def test_doctor_reports_detected_project_shape(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["doctor", str(project_path)])

    assert result.exit_code == 0
    assert "Archetype doctor" in result.output
    assert "architecture.py: missing" in result.output
    assert "Layout: unknown" in result.output
    assert "Package: not detected" in result.output
    assert "Modules discovered:" in result.output
    assert "Package roots:" in result.output


def test_graph_command_exports_mermaid_import_graph(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["graph", str(project_path), "--format", "mermaid"])

    assert result.exit_code == 0
    assert "graph LR" in result.output
    assert "simple_project.api" in result.output
    assert "-->" in result.output


def test_graph_command_exports_json_import_graph(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["graph", str(project_path), "--format", "json"])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["schema_version"] == 1
    assert "simple_project.api" in payload["nodes"]
    assert any(
        edge["source"] == "simple_project.api"
        and edge["target"] == "simple_project.db"
        and edge["line"] > 0
        for edge in payload["edges"]
    )


def test_check_record_trend_and_trend_command_round_trip(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    trend_path = tmp_path / "trend.jsonl"
    runner = CliRunner()

    check_result = runner.invoke(
        cli, ["check", str(project_path), "--record-trend", str(trend_path)]
    )
    assert check_result.exit_code == 1
    assert trend_path.is_file()

    # A second run appends rather than overwriting.
    runner.invoke(cli, ["check", str(project_path), "--record-trend", str(trend_path)])

    trend_result = runner.invoke(cli, ["trend", str(trend_path)])
    assert trend_result.exit_code == 0
    assert "Trend (2 runs):" in trend_result.output

    trend_json_result = runner.invoke(cli, ["trend", str(trend_path), "--format", "json"])
    assert trend_json_result.exit_code == 0
    entries = json.loads(trend_json_result.output)
    assert len(entries) == 2
    assert entries[0]["violations"]["total"] == 1
    assert entries[0]["summary"]["failed"] == 1


def test_trend_command_errors_on_missing_file(tmp_path: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(cli, ["trend", str(tmp_path / "missing.jsonl")])

    assert result.exit_code != 0


def test_cli_exits_zero_when_only_warned_rules_have_violations(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, warn",
                "",
                "@rule('warn-only-rule')",
                "@warn",
                "def _warn_only_rule() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "⚠ warn-only-rule" in result.output
    assert "Summary: 0 passed, 0 failed, 1 warned, 0 skipped, 1 total rules." in result.output


def test_cli_summary_includes_warned_count(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, warn",
                "",
                "@rule('pass-rule')",
                "def _pass_rule() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
                "@rule('warn-rule')",
                "@warn",
                "def _warn_rule() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "Summary: 1 passed, 0 failed, 1 warned, 0 skipped, 2 total rules." in result.output


def test_cli_exits_zero_when_all_rules_are_skipped(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule, skip",
                "",
                "@rule('skipped-rule')",
                "@skip",
                "def _skipped_rule() -> None:",
                "    raise AssertionError('must never execute')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "— skipped-rule" in result.output
    assert "Summary: 0 passed, 0 failed, 0 warned, 1 skipped, 1 total rules." in result.output


def test_cli_summary_includes_skipped_count(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, skip",
                "",
                "@rule('pass-rule')",
                "def _pass_rule() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
                "@rule('skipped-rule')",
                "@skip",
                "def _skipped_rule() -> None:",
                "    raise AssertionError('must never execute')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "Summary: 1 passed, 0 failed, 0 warned, 1 skipped, 2 total rules." in result.output


def test_cli_exits_one_when_rule_times_out(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "import time",
                "from archetype import rule",
                "",
                "@rule('slow-rule', timeout=0.05)",
                "def _slow_rule() -> None:",
                "    time.sleep(0.5)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1


def test_cli_prints_timeout_indicator_with_clock_and_duration(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "import time",
                "from archetype import rule",
                "",
                "@rule('slow-rule', timeout=0.05)",
                "def _slow_rule() -> None:",
                "    time.sleep(0.5)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert "⏱ slow-rule (timed out after 0.05s)" in result.output
    assert "Summary: 0 passed, 0 failed, 0 warned, 0 skipped, 1 timeout, 1 total rules." in result.output


def test_cli_outputs_skip_reason_when_provided(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule, skip",
                "",
                "@rule('skipped-rule')",
                "@skip(reason='Fixing in refactor-auth branch')",
                "def _skipped_rule() -> None:",
                "    raise AssertionError('must never execute')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "— skipped-rule (Fixing in refactor-auth branch)" in result.output


def test_cli_exits_zero_when_since_filters_out_all_violations(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, since",
                "",
                "@rule('api-must-not-import-db')",
                "@since('2999-01-01')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    assert "✓ api-must-not-import-db (since 2999-01-01)" in result.output
    assert "Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules." in result.output


def test_cli_outputs_since_date_next_to_rule_name(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, since",
                "",
                "@rule('api-must-not-import-db')",
                "@since('2000-01-01')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 1
    assert "✗ api-must-not-import-db (since 2000-01-01)" in result.output


def test_cli_group_flag_passes_group_filter_to_registry_run_all(
    tmp_path: Path,
    monkeypatch,
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import group, rule",
                "",
                "with group('Layer boundaries'):",
                "    @rule('simple-rule')",
                "    def _simple_rule() -> None:",
                "        return None",
                "",
            ]
        ),
        encoding="utf-8",
    )

    captured: dict[str, str | int | None] = {"group_filter": None, "workers": None}

    def fake_run_all(
        *,
        group_filter: str | None = None,
        workers: int = 1,
        rule_policies=None,
        rule_filter=(),
    ):
        _ = rule_policies
        captured["group_filter"] = group_filter
        captured["workers"] = workers
        return []

    monkeypatch.setattr("archetype.check.registry.run_all", fake_run_all)
    runner = CliRunner()

    result = runner.invoke(
        cli, ["check", str(project_path), "--group", "Layer boundaries"]
    )

    assert result.exit_code == 0
    assert captured["group_filter"] == "Layer boundaries"
    assert captured["workers"] == 1


def test_cli_group_flag_with_unknown_group_exits_one(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import group, imports, rule",
                "",
                "with group('Layer boundaries'):",
                "    @rule('api-not-db')",
                "    def _rule_api_not_db() -> None:",
                "        imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--group", "No such group"])

    assert result.exit_code == 1
    assert (
        "Error: no rules in group 'No such group'. "
        "Available groups: Layer boundaries." in result.output
    )
    assert "Summary:" not in result.output


def test_cli_no_cache_flag_passes_no_cache_to_load_project(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import rule\n\n\n@rule('noop')\ndef _noop() -> None:\n    return None\n",
        encoding="utf-8",
    )

    captured: dict[str, object | None] = {"no_cache": None, "exclude_patterns": None}

    def fake_load_project(
        _project_root: Path,
        src_root: Path | None = None,
        no_cache: bool = False,
        exclude_patterns=None,
        include_type_checking: bool = False,
        packages: list[str] | None = None,
    ) -> None:
        _ = src_root
        captured["no_cache"] = no_cache
        captured["exclude_patterns"] = exclude_patterns

    monkeypatch.setattr("archetype.check.load_project", fake_load_project)
    monkeypatch.setattr(
        "archetype.check.registry.run_all",
        lambda *, group_filter=None, workers=1, rule_policies=None, rule_filter=(): [],
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--no-cache"])

    assert result.exit_code == 0
    assert captured["no_cache"] is True
    assert captured["exclude_patterns"] == []


def test_cli_exclude_flag_is_repeatable_and_passes_patterns_to_load_project(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import rule\n\n\n@rule('noop')\ndef _noop() -> None:\n    return None\n",
        encoding="utf-8",
    )

    captured: dict[str, object | None] = {"exclude_patterns": None}

    def fake_load_project(
        _project_root: Path,
        src_root: Path | None = None,
        no_cache: bool = False,
        exclude_patterns=None,
        include_type_checking: bool = False,
        packages: list[str] | None = None,
    ) -> None:
        _ = src_root
        _ = no_cache
        captured["exclude_patterns"] = exclude_patterns

    monkeypatch.setattr("archetype.check.load_project", fake_load_project)
    monkeypatch.setattr(
        "archetype.check.registry.run_all",
        lambda *, group_filter=None, workers=1, rule_policies=None, rule_filter=(): [],
    )
    runner = CliRunner()

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--exclude",
            "/vendor/",
            "--exclude",
            "/migrations/",
        ],
    )

    assert result.exit_code == 0
    assert captured["exclude_patterns"] == ["/vendor/", "/migrations/"]


def test_cli_exclude_patterns_from_pyproject_are_applied(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    vendor_pkg = project_path / "vendor"
    vendor_pkg.mkdir(parents=True)
    (vendor_pkg / "__init__.py").write_text("", encoding="utf-8")
    (vendor_pkg / "helpers.py").write_text("VALUE = 1\n", encoding="utf-8")

    api_module = project_path / "simple_project" / "api.py"
    api_module.write_text(
        "\n".join(
            [
                "from simple_project import db",
                "from simple_project import services",
                "from simple_project.internal import tokens",
                "from vendor import helpers",
                "",
                "def handle() -> None:",
                "    return None",
            ]
        ),
        encoding="utf-8",
    )
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-vendor')",
                "def _rule_api_not_vendor() -> None:",
                "    imports('simple_project.api').must_not_import('vendor.*')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()
    pyproject_path = project_path / "pyproject.toml"
    pyproject_path.write_text(
        '[tool.archetype]\npackages = ["simple_project", "vendor"]\n',
        encoding="utf-8",
    )

    without_config = runner.invoke(cli, ["check", str(project_path)])
    pyproject_path.write_text(
        "\n".join(
            [
                "[tool.archetype]",
                'packages = ["simple_project", "vendor"]',
                'exclude = ["/vendor/"]',
            ]
        ),
        encoding="utf-8",
    )
    with_config = runner.invoke(cli, ["check", str(project_path)])

    assert without_config.exit_code == 1
    assert with_config.exit_code == 0


def test_cli_exclude_patterns_from_archetype_toml_are_applied(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    vendor_pkg = project_path / "vendor"
    vendor_pkg.mkdir(parents=True)
    (vendor_pkg / "__init__.py").write_text("", encoding="utf-8")
    (vendor_pkg / "helpers.py").write_text("VALUE = 1\n", encoding="utf-8")

    (project_path / "simple_project" / "api.py").write_text(
        "\n".join(
            [
                "from vendor import helpers",
                "",
                "def handle() -> None:",
                "    return None",
            ]
        ),
        encoding="utf-8",
    )
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-vendor')",
                "def _rule_api_not_vendor() -> None:",
                "    imports('simple_project.api').must_not_import('vendor.*')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (project_path / "archetype.toml").write_text(
        "\n".join(
            [
                'exclude = ["/vendor/"]',
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0


def test_cli_defaults_from_archetype_toml_are_applied(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import group, rule\n\n\nwith group('core'):\n"
        "    @rule('api-not-db')\n    def _noop() -> None:\n        return None\n",
        encoding="utf-8",
    )
    (project_path / "archetype.toml").write_text(
        "\n".join(
            [
                'format = "json"',
                "quiet = true",
                'group = "core"',
                'exclude = ["/vendor/"]',
                "workers = 3",
                "cache = false",
                "",
                "[rules]",
                '"api-not-db" = "warning"',
            ]
        ),
        encoding="utf-8",
    )

    captured: dict[str, object | None] = {
        "group_filter": None,
        "workers": None,
        "no_cache": None,
        "exclude_patterns": None,
        "rule_policies": None,
    }

    def fake_load_project(
        _project_root: Path,
        src_root: Path | None = None,
        no_cache: bool = False,
        exclude_patterns=None,
        include_type_checking: bool = False,
        packages: list[str] | None = None,
    ) -> None:
        _ = src_root
        captured["no_cache"] = no_cache
        captured["exclude_patterns"] = exclude_patterns

    def fake_run_all(
        *,
        group_filter: str | None = None,
        workers: int = 1,
        rule_policies=None,
        rule_filter=(),
    ):
        captured["group_filter"] = group_filter
        captured["workers"] = workers
        captured["rule_policies"] = rule_policies
        return []

    monkeypatch.setattr("archetype.check.load_project", fake_load_project)
    monkeypatch.setattr("archetype.check.registry.run_all", fake_run_all)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["summary"]["total"] == 0
    assert captured["group_filter"] == "core"
    assert captured["workers"] == 3
    assert captured["no_cache"] is True
    assert captured["exclude_patterns"] == ["/vendor/"]
    assert captured["rule_policies"] == {"api-not-db": "warning"}


def test_cli_defaults_from_archetype_toml_accept_sarif_format(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import rule\n\n\n@rule('noop')\ndef _noop() -> None:\n    return None\n",
        encoding="utf-8",
    )
    (project_path / "archetype.toml").write_text(
        'format = "sarif"',
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["version"] == "2.1.0"
    assert payload["runs"][0]["results"] == []


def test_cli_flags_override_archetype_toml_defaults(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import group, rule\n\n\nwith group('override-group'):\n"
        "    @rule('noop')\n    def _noop() -> None:\n        return None\n",
        encoding="utf-8",
    )
    (project_path / "archetype.toml").write_text(
        "\n".join(
            [
                'format = "json"',
                "quiet = true",
                'group = "core"',
                'exclude = ["/vendor/"]',
                "workers = 5",
                "cache = false",
            ]
        ),
        encoding="utf-8",
    )

    captured: dict[str, object | None] = {
        "group_filter": None,
        "workers": None,
        "no_cache": None,
        "exclude_patterns": None,
    }

    def fake_load_project(
        _project_root: Path,
        src_root: Path | None = None,
        no_cache: bool = False,
        exclude_patterns=None,
        include_type_checking: bool = False,
        packages: list[str] | None = None,
    ) -> None:
        _ = src_root
        captured["no_cache"] = no_cache
        captured["exclude_patterns"] = exclude_patterns

    def fake_run_all(
        *,
        group_filter: str | None = None,
        workers: int = 1,
        rule_policies=None,
        rule_filter=(),
    ):
        _ = rule_policies
        captured["group_filter"] = group_filter
        captured["workers"] = workers
        return []

    monkeypatch.setattr("archetype.check.load_project", fake_load_project)
    monkeypatch.setattr("archetype.check.registry.run_all", fake_run_all)
    runner = CliRunner()

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--format",
            "text",
            "--no-quiet",
            "--group",
            "override-group",
            "--exclude",
            "/migrations/",
            "--workers",
            "2",
            "--cache",
        ],
    )

    assert result.exit_code == 0
    assert "Summary: 0 passed, 0 failed, 0 warned, 0 skipped, 0 total rules." in result.output
    assert captured["group_filter"] == "override-group"
    assert captured["workers"] == 2
    assert captured["no_cache"] is False
    assert captured["exclude_patterns"] == ["/migrations/"]


def test_cli_rule_policy_warning_downgrades_failure_to_warning(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-not-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (project_path / "archetype.toml").write_text(
        "\n".join(
            [
                'format = "json"',
                "",
                "[rules]",
                '"api-not-db" = "warning"',
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["summary"]["failed"] == 0
    assert payload["summary"]["warned"] == 1
    assert payload["rules"][0]["status"] == "warned"
    assert payload["rules"][0]["policy"] == "warning"


def test_cli_rule_policy_off_skips_rule_without_running_it(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule",
                "",
                "@rule('disabled-rule')",
                "def _disabled_rule() -> None:",
                "    raise RuntimeError('should not run')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (project_path / "archetype.toml").write_text(
        "\n".join(
            [
                'format = "json"',
                "",
                '[rules."disabled-rule"]',
                'policy = "off"',
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path)])

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["summary"]["skipped"] == 1
    assert payload["rules"][0]["status"] == "off"
    assert payload["rules"][0]["policy"] == "off"
    assert payload["rules"][0]["violations"] == []


def test_cli_quiet_flag_is_accepted(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('pass-rule')",
                "def _pass_rule() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert result.exit_code == 0
    assert "No such option" not in result.output


def test_cli_format_flag_is_accepted(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('pass-rule')",
                "def _pass_rule() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--format", "json"])

    assert result.exit_code == 0
    assert "No such option" not in result.output
    payload = json.loads(result.output)
    assert payload["schema_version"] == 3
    assert payload["summary"]["total"] == 1


def test_cli_format_json_outputs_parseable_json(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--format", "json"])

    payload = json.loads(result.output)
    assert isinstance(payload, dict)
    assert payload["schema_version"] == 3
    assert "summary" in payload
    assert "violations" in payload
    assert "rules" in payload


def test_cli_format_json_file_paths_are_relative_to_the_project(tmp_path: Path) -> None:
    """Schema 3: `file` is relative to the project root, as in SARIF and baselines."""
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import imports, rule\n"
        "\n"
        "@rule('api-must-not-import-db')\n"
        "def _rule_api_not_db() -> None:\n"
        "    imports('simple_project.api').must_not_import('simple_project.db')\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(project_path), "--format", "json"])

    assert result.exit_code == 1
    payload = json.loads(result.output)
    [violation] = payload["rules"][0]["violations"]
    assert violation["file"] == "simple_project/api.py"
    assert str(tmp_path.as_posix()) not in result.output


def test_cli_format_sarif_outputs_parseable_sarif(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--format", "sarif"])

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["version"] == "2.1.0"
    run = payload["runs"][0]
    assert run["tool"]["driver"]["rules"][0]["id"] == "api-must-not-import-db"
    sarif_result = run["results"][0]
    assert sarif_result["ruleId"] == "api-must-not-import-db"
    assert sarif_result["level"] == "error"
    assert sarif_result["message"]["text"].startswith(
        "api-must-not-import-db: Module 'simple_project.api' must not import"
    )
    assert sarif_result["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "simple_project/api.py"},
        "region": {"startLine": 7},
    }


def test_cli_format_json_summary_counts_are_correct(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--format", "json"])

    payload = json.loads(result.output)
    assert payload["summary"] == {
        "passed": 2,
        "failed": 1,
        "warned": 2,
        "skipped": 1,
        "total": 6,
    }
    assert payload["violations"] == {"total": 3, "new": 3, "suppressed": 0}


def test_cli_format_json_quiet_outputs_parseable_json_with_full_summary(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(
        cli, ["check", str(project_path), "--format", "json", "--quiet"]
    )

    payload = json.loads(result.output)
    assert payload["summary"] == {
        "passed": 2,
        "failed": 1,
        "warned": 2,
        "skipped": 1,
        "total": 6,
    }
    assert payload["violations"] == {"total": 3, "new": 3, "suppressed": 0}
    assert isinstance(payload["rules"], list)
    assert len(payload["rules"]) == 6


def test_cli_write_baseline_creates_valid_json_file(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    baseline_path = tmp_path / "archetype-baseline.json"
    runner = CliRunner()

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--write-baseline",
            str(baseline_path),
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(baseline_path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert isinstance(payload["violations"], list)
    assert len(payload["violations"]) == 1
    violation = payload["violations"][0]
    assert violation["rule"] == "api-must-not-import-db"
    assert violation["module"] == "simple_project.api"
    assert violation["file"] == "simple_project/api.py"
    assert violation["line"] == 7
    assert violation["target"] == "simple_project.db"


@pytest.mark.parametrize("legacy", [False, True])
def test_cli_baseline_survives_a_line_shift_but_not_an_extra_import(
    tmp_path: Path, legacy: bool
) -> None:
    project = _make_project_copy(tmp_path)
    (project / "architecture.py").write_text(
        "from archetype import imports, rule\n"
        "@rule('no-db')\n"
        "def check():\n"
        "    imports('simple_project.api').must_not_import('simple_project.db')\n",
        encoding="utf-8",
    )
    api = project / "simple_project" / "api.py"
    source = api.read_text(encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    runner = CliRunner()
    args = ["check", str(project), "--format", "json"]
    assert runner.invoke(cli, [*args, "--write-baseline", str(baseline)]).exit_code == 1
    if legacy:
        # Snapshots written before target was added only have the original seven fields.
        payload = json.loads(baseline.read_text(encoding="utf-8"))
        payload["violations"][0].pop("target", None)
        baseline.write_text(json.dumps(payload), encoding="utf-8")

    args.extend(["--baseline", str(baseline)])
    api.write_text("\n\n" + source, encoding="utf-8")
    shifted = runner.invoke(cli, args)
    assert shifted.exit_code == 0
    assert json.loads(shifted.output)["violations"] == {"total": 1, "new": 0, "suppressed": 1}

    api.write_text("\n\n" + source + "\nfrom simple_project import db\n", encoding="utf-8")
    extra = runner.invoke(cli, args)
    assert extra.exit_code == 1
    report = json.loads(extra.output)
    assert report["violations"] == {"total": 2, "new": 1, "suppressed": 1}
    new_line = len(api.read_text(encoding="utf-8").splitlines())
    assert report["rules"][0]["violations"][0]["line"] == new_line


def test_cli_baseline_suppresses_existing_violations_and_exits_zero(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    baseline_path = tmp_path / "archetype-baseline.json"
    runner = CliRunner()

    write_result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--write-baseline",
            str(baseline_path),
        ],
    )
    suppress_result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--baseline",
            str(baseline_path),
        ],
    )

    assert write_result.exit_code == 1
    assert suppress_result.exit_code == 0
    assert "Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules." in suppress_result.output


def test_cli_exit_code_is_non_zero_only_for_new_violations_with_baseline(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
                "@rule('main-must-not-import-db')",
                "def _rule_main_not_db() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    baseline_path = tmp_path / "archetype-baseline.json"
    runner = CliRunner()

    write_result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--write-baseline",
            str(baseline_path),
        ],
    )
    assert write_result.exit_code == 1

    (project_path / "simple_project" / "main.py").write_text(
        "\n".join(
            [
                '"""Entry module for the simple fixture project."""',
                "",
                "from simple_project import api",
                "from simple_project import db",
            ]
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--baseline",
            str(baseline_path),
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["summary"]["failed"] == 1
    assert payload["violations"] == {"total": 2, "new": 1, "suppressed": 1}


def _write_chain_project(root: Path) -> None:
    files = {
        "myapp/__init__.py": "",
        "myapp/front/__init__.py": "",
        "myapp/front/api.py": "import myapp.service\n",
        "myapp/service.py": "import myapp.old\n",
        "myapp/old.py": "import myapp.storage.db\n",
        "myapp/new.py": "import myapp.storage.db\n",
        "myapp/storage/__init__.py": "",
        "myapp/storage/db.py": "",
        "architecture.py": (
            "from archetype import imports, rule\n\n"
            '@rule("front-not-storage")\n'
            "def front_not_storage():\n"
            '    imports("myapp.front").must_not_depend_on("myapp.storage.*")\n'
        ),
    }
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_cli_baseline_must_not_depend_on_survives_middle_chain_change(tmp_path: Path) -> None:
    _write_chain_project(tmp_path)
    baseline = tmp_path / "baseline.json"
    runner = CliRunner()
    base_args = ["check", str(tmp_path), "--no-cache", "--format", "json"]

    written = runner.invoke(cli, [*base_args, "--write-baseline", str(baseline)])
    assert written.exit_code == 1
    saved = json.loads(baseline.read_text(encoding="utf-8"))
    assert len(saved["violations"]) == 1
    assert saved["violations"][0]["target"] is None
    assert saved["violations"][0]["fingerprint"] == "myapp.front.api → myapp.storage.db"

    # Unchanged project passes against baseline.
    unchanged = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert unchanged.exit_code == 0
    assert json.loads(unchanged.output)["violations"] == {"total": 1, "new": 0, "suppressed": 1}

    # Changing only the middle of the import chain stays suppressed.
    (tmp_path / "myapp" / "service.py").write_text("import myapp.new\n", encoding="utf-8")
    middle_changed = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert middle_changed.exit_code == 0
    assert json.loads(middle_changed.output)["violations"] == {
        "total": 1,
        "new": 0,
        "suppressed": 1,
    }

    # A new source module depending on the same target is reported as new.
    web = tmp_path / "myapp" / "front" / "web.py"
    web.write_text("import myapp.service\n", encoding="utf-8")
    new_source = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert new_source.exit_code == 1
    new_source_report = json.loads(new_source.output)
    assert new_source_report["violations"] == {"total": 2, "new": 1, "suppressed": 1}
    assert new_source_report["rules"][0]["violations"][0]["module"] == "myapp.front.web"

    # A new target module reached by the original source is also reported as new.
    web.write_text("", encoding="utf-8")
    (tmp_path / "myapp" / "storage" / "cache.py").write_text("", encoding="utf-8")
    (tmp_path / "myapp" / "new.py").write_text(
        "import myapp.storage.db\nimport myapp.storage.cache\n",
        encoding="utf-8",
    )
    new_target = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert new_target.exit_code == 1
    new_target_report = json.loads(new_target.output)
    assert new_target_report["violations"] == {"total": 2, "new": 1, "suppressed": 1}
    assert new_target_report["rules"][0]["violations"][0]["target"] == "myapp.storage.cache"


@pytest.mark.parametrize("legacy_without_target", [False, True])
def test_cli_baseline_must_not_depend_on_keeps_existing_baseline_working(
    tmp_path: Path, legacy_without_target: bool
) -> None:
    _write_chain_project(tmp_path)
    baseline = tmp_path / "baseline.json"
    runner = CliRunner()
    base_args = ["check", str(tmp_path), "--no-cache", "--format", "json"]

    assert runner.invoke(cli, [*base_args, "--write-baseline", str(baseline)]).exit_code == 1
    payload = json.loads(baseline.read_text(encoding="utf-8"))
    for entry in payload["violations"]:
        entry.pop("fingerprint", None)
        if legacy_without_target:
            entry.pop("target", None)
    baseline.write_text(json.dumps(payload), encoding="utf-8")

    result = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert result.exit_code == 0
    assert json.loads(result.output)["violations"] == {"total": 1, "new": 0, "suppressed": 1}


def test_cli_baseline_must_not_depend_on_external_survives_middle_change(tmp_path: Path) -> None:
    files = {
        "myapp/__init__.py": "",
        "myapp/api.py": "import myapp.old\n",
        "myapp/old.py": "import sqlalchemy\n",
        "myapp/new.py": "import sqlalchemy\n",
        "architecture.py": (
            "from archetype import imports, rule\n\n"
            '@rule("api-not-sqlalchemy")\n'
            "def api_not_sqlalchemy():\n"
            '    imports("myapp.api").must_not_depend_on("sqlalchemy")\n'
        ),
    }
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    baseline = tmp_path / "baseline.json"
    runner = CliRunner()
    base_args = ["check", str(tmp_path), "--no-cache", "--format", "json"]

    assert runner.invoke(cli, [*base_args, "--write-baseline", str(baseline)]).exit_code == 1
    (tmp_path / "myapp" / "api.py").write_text("import myapp.new\n", encoding="utf-8")

    result = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert result.exit_code == 0
    assert json.loads(result.output)["violations"] == {"total": 1, "new": 0, "suppressed": 1}


def test_cli_baseline_indirect_layers_and_independent_survive_middle_change(
    tmp_path: Path,
) -> None:
    files = {
        "myapp/__init__.py": "",
        "myapp/high.py": "",
        "myapp/low.py": "import myapp.old_helper\n",
        "myapp/old_helper.py": "import myapp.high\nimport myapp.orders\n",
        "myapp/new_helper.py": "import myapp.high\nimport myapp.orders\n",
        "myapp/billing.py": "import myapp.old_helper\n",
        "myapp/orders.py": "",
        "architecture.py": (
            "from archetype import rule\n"
            "from archetype.rules import independent, layers\n\n"
            '@rule("layers-indirect")\n'
            "def check_layers():\n"
            '    layers(["myapp.high", "myapp.low"]).are_ordered(indirect=True)\n\n'
            '@rule("independent-indirect")\n'
            "def check_independent():\n"
            '    independent(["myapp.billing", "myapp.orders"], indirect=True)\n'
        ),
    }
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    baseline = tmp_path / "baseline.json"
    runner = CliRunner()
    base_args = ["check", str(tmp_path), "--no-cache", "--format", "json"]

    assert runner.invoke(cli, [*base_args, "--write-baseline", str(baseline)]).exit_code == 1
    (tmp_path / "myapp" / "low.py").write_text("import myapp.new_helper\n", encoding="utf-8")
    (tmp_path / "myapp" / "billing.py").write_text("import myapp.new_helper\n", encoding="utf-8")

    result = runner.invoke(cli, [*base_args, "--baseline", str(baseline)])
    assert result.exit_code == 0
    assert json.loads(result.output)["violations"] == {"total": 2, "new": 0, "suppressed": 2}


def test_cli_format_text_behavior_is_unchanged(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    default_result = runner.invoke(cli, ["check", str(project_path)])
    text_result = runner.invoke(cli, ["check", str(project_path), "--format", "text"])

    assert default_result.exit_code == text_result.exit_code
    assert default_result.output == text_result.output


def test_cli_exit_code_is_identical_for_text_and_json_formats(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    text_result = runner.invoke(cli, ["check", str(project_path), "--format", "text"])
    json_result = runner.invoke(cli, ["check", str(project_path), "--format", "json"])

    assert text_result.exit_code == json_result.exit_code


def test_cli_quiet_mode_hides_passing_rules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert "pass-rule" not in result.output
    assert "group-pass-rule" not in result.output


def test_cli_quiet_mode_shows_failing_rules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert "✗ fail-rule" in result.output


def test_cli_quiet_mode_shows_warned_rules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert "⚠ warn-rule" in result.output
    assert "⚠ group-warn-rule" in result.output


def test_cli_quiet_mode_hides_skipped_rules(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert "skipped-rule" not in result.output


def test_cli_quiet_mode_summary_shows_full_counts(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert (
        "Summary: 2 passed, 1 failed, 2 warned, 1 skipped, 6 total rules."
        in result.output
    )


def test_cli_quiet_mode_hides_group_headers_when_all_rules_passed(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert "All pass group" not in result.output


def test_cli_quiet_mode_keeps_group_header_with_warning_or_failure(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert "Warning group" in result.output


def test_cli_exit_code_is_identical_with_and_without_quiet(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    normal_result = runner.invoke(cli, ["check", str(project_path)])
    quiet_result = runner.invoke(cli, ["check", str(project_path), "--quiet"])

    assert normal_result.exit_code == quiet_result.exit_code


def test_cli_quiet_short_flag_matches_long_flag_behavior(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_quiet_mode_fixture(project_path)
    runner = CliRunner()

    long_result = runner.invoke(cli, ["check", str(project_path), "--quiet"])
    short_result = runner.invoke(cli, ["check", str(project_path), "-q"])

    assert long_result.exit_code == short_result.exit_code
    assert long_result.output == short_result.output


def test_cli_changed_from_accepts_branch_name_and_scopes_reporting(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    changed_file = (project_path / "simple_project" / "api.py").resolve()

    captured: dict[str, str | None] = {"ref": None}

    def fake_changed_from(
        ref: str,
        _root: Path,
        *,
        exclude_patterns=None,
    ) -> set[Path]:
        _ = exclude_patterns
        captured["ref"] = ref
        return {changed_file}

    monkeypatch.setattr("archetype.check.get_files_changed_from", fake_changed_from)
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--changed-from", "origin/main"])

    assert result.exit_code == 1
    assert captured["ref"] == "origin/main"
    assert "Scope: changed-files mode from 'origin/main' (1 changed Python files)" in result.output
    assert "✗ api-must-not-import-db" in result.output


def test_cli_changed_from_accepts_commit_sha_and_filters_out_of_scope_violations(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()
    sha = "a1b2c3d4"

    monkeypatch.setattr(
        "archetype.check.get_files_changed_from",
        lambda *_args, **_kwargs: set(),
    )

    result = runner.invoke(cli, ["check", str(project_path), "--changed-from", sha])

    assert result.exit_code == 0
    assert f"Scope: changed-files mode from '{sha}' (0 changed Python files)" in result.output
    assert "✓ api-must-not-import-db" in result.output


def test_cli_changed_from_json_includes_scope_metadata(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    changed_file = (project_path / "simple_project" / "api.py").resolve()
    runner = CliRunner()

    monkeypatch.setattr(
        "archetype.check.get_files_changed_from",
        lambda *_args, **_kwargs: {changed_file},
    )

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--changed-from",
            "origin/main",
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["scope"] == {
        "mode": "changed-files",
        "changed_from": "origin/main",
        "changed_files_count": 1,
        "changed_files": ["simple_project/api.py"],
    }


def test_cli_changed_from_json_violation_counts_reflect_scoped_results(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    monkeypatch.setattr(
        "archetype.check.get_files_changed_from",
        lambda *_args, **_kwargs: set(),
    )

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--changed-from",
            "origin/main",
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["summary"] == {
        "passed": 1,
        "failed": 0,
        "warned": 0,
        "skipped": 0,
        "total": 1,
    }
    assert payload["violations"] == {"total": 0, "new": 0, "suppressed": 0}
    assert payload["rules"][0]["status"] == "passed"
    assert payload["rules"][0]["violations"] == []


def test_cli_changed_from_scope_ignores_excluded_paths(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()
    changed_file = (project_path / "vendor" / "helpers.py").resolve()

    monkeypatch.setattr(
        "archetype.check.get_files_changed_from",
        lambda *_args, **_kwargs: {changed_file},
    )

    result = runner.invoke(
        cli,
        [
            "check",
            str(project_path),
            "--changed-from",
            "origin/main",
            "--exclude",
            "/vendor/",
        ],
    )

    assert result.exit_code == 0
    assert "Scope: changed-files mode from 'origin/main' (0 changed Python files)" in result.output


def test_cli_install_hook_creates_pre_commit_hook(
    tmp_path: Path,
    monkeypatch,
) -> None:
    project_path = tmp_path / "project"
    project_path.mkdir()
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"

    monkeypatch.setattr(
        "archetype.check._resolve_git_hook_paths",
        lambda _path: (project_path, hook_path),
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["install-hook", str(project_path)])

    assert result.exit_code == 0
    content = hook_path.read_text(encoding="utf-8")
    assert content.startswith("#!/bin/sh")
    assert "# >>> archetype pre-commit hook >>>" in content
    assert 'archetype check "$repo_root"' in content
    if sys.platform != "win32":
        # os.chmod's execute bits are a POSIX-only concept; NTFS has no
        # equivalent, so Python's chmod on native Windows is a no-op here.
        # The hook itself is only ever run through sh (Linux/macOS/WSL/Git
        # Bash), where this bit is what actually matters.
        assert hook_path.stat().st_mode & 0o111


def test_cli_install_hook_is_idempotent(
    tmp_path: Path,
    monkeypatch,
) -> None:
    project_path = tmp_path / "project"
    project_path.mkdir()
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"

    monkeypatch.setattr(
        "archetype.check._resolve_git_hook_paths",
        lambda _path: (project_path, hook_path),
    )
    runner = CliRunner()

    first = runner.invoke(cli, ["install-hook", str(project_path)])
    second = runner.invoke(cli, ["install-hook", str(project_path)])

    assert first.exit_code == 0
    assert second.exit_code == 0
    content = hook_path.read_text(encoding="utf-8")
    assert content.count("# >>> archetype pre-commit hook >>>") == 1
    assert "already installed" in second.output


def test_cli_install_hook_appends_to_existing_pre_commit_hook(
    tmp_path: Path,
    monkeypatch,
) -> None:
    project_path = tmp_path / "project"
    project_path.mkdir()
    hook_path = tmp_path / ".git" / "hooks" / "pre-commit"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.write_text(
        "\n".join(
            [
                "#!/bin/sh",
                "echo \"existing pre-commit checks\"",
                "",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "archetype.check._resolve_git_hook_paths",
        lambda _path: (project_path, hook_path),
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["install-hook", str(project_path)])

    assert result.exit_code == 0
    content = hook_path.read_text(encoding="utf-8")
    assert "existing pre-commit checks" in content
    assert "# >>> archetype pre-commit hook >>>" in content
    assert "Appended Archetype block" in result.output


@pytest.mark.parametrize("hooks_path", [None, ".githooks"])
def test_cli_install_hook_for_projects_in_subfolders(
    tmp_path: Path, hooks_path: str | None
) -> None:
    """Regression: the hook was written outside the repository and checked its root."""
    repo = tmp_path / "repo"
    for folder in ("backend", "my $app"):
        (repo / folder).mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    if hooks_path is not None:
        subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", hooks_path], check=True)
    hook_path = repo / (hooks_path or ".git/hooks") / "pre-commit"
    runner = CliRunner()

    first = runner.invoke(cli, ["install-hook", str(repo / "backend")])
    assert first.exit_code == 0, first.output
    assert not (tmp_path / ".git").exists()
    assert not (tmp_path / ".githooks").exists()
    second = runner.invoke(cli, ["install-hook", str(repo / "my $app")])
    again = runner.invoke(cli, ["install-hook", str(repo / "backend")])

    assert "Updated Archetype block" in second.output
    assert "already installed" in again.output
    content = hook_path.read_bytes().decode("utf-8")
    assert "\r" not in content
    assert [line for line in content.splitlines() if line.startswith("archetype check")] == [
        'archetype check "$repo_root/backend" || exit 1',
        'archetype check "$repo_root/my \\$app" || exit 1',
    ]


def test_cli_install_hook_errors_when_git_paths_cannot_be_resolved(
    tmp_path: Path,
    monkeypatch,
) -> None:
    project_path = tmp_path / "project"
    project_path.mkdir()

    def _raise(_path: Path) -> tuple[Path, Path]:
        raise ValueError("Unable to resolve git hooks path: fatal: not a git repository")

    monkeypatch.setattr("archetype.check._resolve_git_hook_paths", _raise)
    runner = CliRunner()

    result = runner.invoke(cli, ["install-hook", str(project_path)])

    assert result.exit_code == 1
    assert "not a git repository" in result.output


def test_cli_github_annotations_flag_emits_github_error_commands(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-import-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(
        cli,
        ["check", str(project_path), "--github-annotations"],
    )

    assert result.exit_code == 1
    assert "::error file=simple_project/api.py,line=7,title=archetype%3A api-must-not-import-db::" in result.output


def test_cli_completion_prints_bash_script_for_explicit_shell(monkeypatch) -> None:
    # BashComplete.source() shells out to a real `bash --version` to check
    # compatibility; that's an environment-dependent side effect unit tests
    # shouldn't depend on, so stub it out.
    monkeypatch.setattr(
        "click.shell_completion.BashComplete._check_version", lambda self: None
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["completion", "bash"])

    assert result.exit_code == 0
    assert "_ARCHETYPE_COMPLETE=bash_complete" in result.output
    assert "complete -o nosort -F _archetype_completion archetype" in result.output


def test_cli_completion_prints_zsh_script_for_explicit_shell() -> None:
    runner = CliRunner()

    result = runner.invoke(cli, ["completion", "zsh"])

    assert result.exit_code == 0
    assert "#compdef archetype" in result.output


def test_cli_completion_prints_fish_script_for_explicit_shell() -> None:
    runner = CliRunner()

    result = runner.invoke(cli, ["completion", "fish"])

    assert result.exit_code == 0
    assert "complete --no-files --command archetype" in result.output


def test_cli_completion_rejects_unsupported_explicit_shell() -> None:
    runner = CliRunner()

    result = runner.invoke(cli, ["completion", "powershell"])

    assert result.exit_code == 2
    assert "Invalid value" in result.output


def test_cli_completion_auto_detects_shell_from_env_var(monkeypatch) -> None:
    monkeypatch.setenv("SHELL", "/usr/bin/zsh")
    runner = CliRunner()

    result = runner.invoke(cli, ["completion"])

    assert result.exit_code == 0
    assert "#compdef archetype" in result.output


def test_cli_completion_auto_detects_shell_with_exe_suffix(monkeypatch) -> None:
    # Git Bash / MSYS on Windows sets $SHELL to a path like
    # /usr/bin/bash.exe rather than /usr/bin/bash.
    monkeypatch.setattr(
        "click.shell_completion.BashComplete._check_version", lambda self: None
    )
    monkeypatch.setenv("SHELL", "/usr/bin/bash.exe")
    runner = CliRunner()

    result = runner.invoke(cli, ["completion"])

    assert result.exit_code == 0
    assert "_ARCHETYPE_COMPLETE=bash_complete" in result.output


def test_cli_completion_errors_when_shell_env_var_missing(monkeypatch) -> None:
    monkeypatch.delenv("SHELL", raising=False)
    runner = CliRunner()

    result = runner.invoke(cli, ["completion"])

    assert result.exit_code == 1
    assert "could not detect your shell" in result.output


def test_cli_completion_errors_when_detected_shell_is_unsupported(monkeypatch) -> None:
    monkeypatch.setenv("SHELL", "/bin/dash")
    runner = CliRunner()

    result = runner.invoke(cli, ["completion"])

    assert result.exit_code == 1
    assert "unsupported shell 'dash'" in result.output


def test_cli_changed_from_keeps_transitive_violation_when_middle_module_changed(
    tmp_path: Path, monkeypatch
) -> None:
    project_path = tmp_path / "project"
    package = project_path / "chain"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from chain import services\n", encoding="utf-8")
    (package / "services.py").write_text("from chain import db\n", encoding="utf-8")
    (package / "db.py").write_text("", encoding="utf-8")
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-must-not-depend-on-db')",
                "def _rule_api_not_depend_db() -> None:",
                "    imports('chain.api').must_not_depend_on('chain.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    # Only the middle module changed; the violating path api -> services -> db
    # passes through it, so the violation must still be reported.
    changed_file = (package / "services.py").resolve()
    monkeypatch.setattr(
        "archetype.check.get_files_changed_from",
        lambda *_args, **_kwargs: {changed_file},
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--changed-from", "origin/main"])

    assert result.exit_code == 1
    assert "✗ api-must-not-depend-on-db" in result.output
def _write_two_rules(project_path: Path) -> None:
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule",
                "",
                "@rule('rule-a')",
                "def _rule_a() -> None:",
                "    return None",
                "",
                "@rule('rule-b')",
                "def _rule_b() -> None:",
                "    return None",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_cli_rule_flag_runs_only_named_rule(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_two_rules(project_path)

    result = CliRunner().invoke(cli, ["check", str(project_path), "--rule", "rule-a"])

    assert result.exit_code == 0
    assert "1 total rules" in result.output
    assert "rule-b" not in result.output


def test_cli_rule_flag_can_be_repeated(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_two_rules(project_path)

    result = CliRunner().invoke(
        cli, ["check", str(project_path), "--rule", "rule-a", "--rule", "rule-b"]
    )

    assert result.exit_code == 0
    assert "2 total rules" in result.output


def test_cli_rule_flag_unknown_name_exits_one(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    _write_two_rules(project_path)

    result = CliRunner().invoke(cli, ["check", str(project_path), "--rule", "nope"])

    assert result.exit_code == 1
    assert "unknown rule 'nope'" in result.output
    assert "rule-a, rule-b" in result.output


def test_cli_group_and_rule_with_no_overlap_exits_one(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import group, rule",
                "",
                "with group('A'):",
                "    @rule('rule-a')",
                "    def _rule_a() -> None:",
                "        return None",
                "",
                "with group('B'):",
                "    @rule('rule-b')",
                "    def _rule_b() -> None:",
                "        return None",
                "",
            ]
        ),
        encoding="utf-8",
    )
    runner = CliRunner()

    result = runner.invoke(cli, ["check", str(project_path), "--group", "A", "--rule", "rule-b"])

    assert result.exit_code == 1
    assert "no rules match both group 'A' and rule 'rule-b'." in result.output


@pytest.mark.parametrize("existing_gitignore", [None, "build/\n"])
def test_check_leaves_project_files_untouched(
    tmp_path: Path, existing_gitignore: str | None
) -> None:
    """Regression: `archetype check` used to create or append to .gitignore,
    and left a __pycache__ next to architecture.py."""
    project_path = _make_project_copy(tmp_path)
    (project_path / "architecture.py").write_text(
        "from archetype import imports, rule\n"
        "@rule('api-not-db')\n"
        "def api_not_db():\n"
        "    imports('simple_project.api').must_not_import('simple_project.main')\n",
        encoding="utf-8",
    )
    if existing_gitignore is not None:
        (project_path / ".gitignore").write_text(existing_gitignore, encoding="utf-8")

    def snapshot() -> dict[str, bytes]:
        return {
            str(path.relative_to(project_path)): path.read_bytes()
            for path in project_path.rglob("*")
            if path.is_file() and ".archetype_cache" not in path.parts
        }

    before = snapshot()
    runner = CliRunner()
    for _ in range(2):  # a cold run writes the cache, a warm run reads it
        result = runner.invoke(cli, ["check", str(project_path)])
        assert result.exit_code == 0, result.output

    assert snapshot() == before
    assert (project_path / ".archetype_cache" / ".gitignore").is_file()

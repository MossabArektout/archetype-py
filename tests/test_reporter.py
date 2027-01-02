"""Tests for reporter formatting and rendering behavior."""

from __future__ import annotations

from pathlib import Path

import pytest

from archetype.analysis.codeowners import (
    Codeowners,
    load_codeowners,
    parse_codeowners_text,
)
from archetype.analysis.models import RuleResult, Violation
from archetype.reporter import (
    JSON_SCHEMA_VERSION,
    SARIF_SCHEMA_URI,
    SARIF_VERSION,
    _violation_detail,
    format_github_annotations,
    format_results,
    format_results_json,
    format_results_sarif,
    format_violation,
    print_results,
)


def _violation() -> Violation:
    return Violation(
        module="simple_project.api",
        file=Path("simple_project/api.py"),
        line=1,
        message="Module 'simple_project.api' must not import 'simple_project.db'",
        target="simple_project.db",
    )


def _results_fixture() -> list[RuleResult]:
    violation = _violation()
    return [
        RuleResult(name="pass-rule", passed=True),
        RuleResult(name="fail-rule", passed=False, violations=[violation]),
        RuleResult(
            name="warn-rule",
            passed=False,
            violations=[violation],
            warned=True,
            is_warning=True,
        ),
        RuleResult(
            name="skipped-rule",
            passed=False,
            skipped=True,
            skip_reason="Deferred",
        ),
        RuleResult(name="group-pass-rule", passed=True, group="All pass group"),
        RuleResult(
            name="group-warn-rule",
            passed=False,
            violations=[violation],
            warned=True,
            is_warning=True,
            group="Warning group",
        ),
    ]


def _render_output(
    renderer: str,
    results: list[RuleResult],
    quiet: bool,
    capsys: pytest.CaptureFixture[str],
    codeowners: Codeowners | None = None,
) -> str:
    if renderer == "format":
        return format_results(results, quiet=quiet, codeowners=codeowners)
    print_results(results, quiet=quiet, codeowners=codeowners)
    return capsys.readouterr().out


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_hides_passing_rules(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "pass-rule" not in output
    assert "group-pass-rule" not in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_shows_failing_rules(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "✗ fail-rule" in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_shows_warned_rules(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "⚠ warn-rule" in output
    assert "⚠ group-warn-rule" in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_hides_skipped_rules(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "skipped-rule" not in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_summary_shows_full_counts(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "Summary: 2 passed, 1 failed, 2 warned, 1 skipped, 6 total rules." in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_hides_all_passed_group_header(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "All pass group" not in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_quiet_mode_keeps_group_header_with_warning(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=True, capsys=capsys)

    assert "Warning group" in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_reporter_default_mode_still_shows_passing_and_skipped(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=False, capsys=capsys)

    assert "pass-rule" in output
    assert "skipped-rule" in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_owner_line_shown_when_codeowners_matches_violation(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    codeowners = parse_codeowners_text("simple_project/api.py @acme/api-team")
    results = [
        RuleResult(name="fail-rule", passed=False, violations=[_violation()]),
    ]

    output = _render_output(renderer, results, quiet=False, capsys=capsys, codeowners=codeowners)

    assert "owner: @acme/api-team" in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_owner_line_omitted_when_codeowners_does_not_match(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    codeowners = parse_codeowners_text("unrelated/path.py @acme/other-team")
    results = [
        RuleResult(name="fail-rule", passed=False, violations=[_violation()]),
    ]

    output = _render_output(renderer, results, quiet=False, capsys=capsys, codeowners=codeowners)

    assert "owner:" not in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_owner_line_omitted_when_no_codeowners_given(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    results = [
        RuleResult(name="fail-rule", passed=False, violations=[_violation()]),
    ]

    output = _render_output(renderer, results, quiet=False, capsys=capsys, codeowners=None)

    assert "owner:" not in output


def test_format_results_json_includes_owners_when_matched() -> None:
    codeowners = parse_codeowners_text("simple_project/api.py @acme/api-team")
    results = [RuleResult(name="fail-rule", passed=False, violations=[_violation()])]

    payload = format_results_json(results, codeowners=codeowners)

    assert payload["rules"][0]["violations"][0]["owners"] == ["@acme/api-team"]


def test_format_results_json_owners_empty_when_no_match() -> None:
    results = [RuleResult(name="fail-rule", passed=False, violations=[_violation()])]

    payload = format_results_json(results)

    assert payload["rules"][0]["violations"][0]["owners"] == []


def test_format_results_sarif_includes_owners_when_matched() -> None:
    codeowners = parse_codeowners_text("simple_project/api.py @acme/api-team")
    results = [RuleResult(name="fail-rule", passed=False, violations=[_violation()])]

    payload = format_results_sarif(results, project_root=Path.cwd(), codeowners=codeowners)

    result_properties = payload["runs"][0]["results"][0]["properties"]
    assert result_properties["owners"] == ["@acme/api-team"]


def test_format_github_annotations_prefixes_owner_mention() -> None:
    codeowners = parse_codeowners_text("simple_project/api.py @acme/api-team")
    results = [RuleResult(name="fail-rule", passed=False, violations=[_violation()])]

    annotations = format_github_annotations(
        results, project_root=Path.cwd(), codeowners=codeowners
    )

    assert len(annotations) == 1
    assert "@acme/api-team: fail-rule:" in annotations[0]


def test_format_github_annotations_no_owner_prefix_when_no_match() -> None:
    codeowners = parse_codeowners_text("unrelated/path.py @acme/other-team")
    results = [RuleResult(name="fail-rule", passed=False, violations=[_violation()])]

    annotations = format_github_annotations(
        results, project_root=Path.cwd(), codeowners=codeowners
    )

    assert len(annotations) == 1
    assert "@acme/other-team" not in annotations[0]
    assert annotations[0].endswith(
        "fail-rule: Module 'simple_project.api' must not import 'simple_project.db'"
    )


def test_format_rule_name_shows_escalate_date_when_present() -> None:
    from archetype.reporter import _format_rule_name

    result = RuleResult(name="no-legacy-imports", passed=False, escalate_date="2026-11-01")
    assert _format_rule_name(result) == "no-legacy-imports (warn until 2026-11-01)"


def test_format_results_json_includes_escalate_date() -> None:
    payload = format_results_json(
        [RuleResult(name="no-legacy-imports", passed=False, escalate_date="2026-11-01")]
    )
    assert payload["rules"][0]["escalate_date"] == "2026-11-01"


def test_format_results_json_includes_schema_version() -> None:
    payload = format_results_json(_results_fixture())

    assert payload["schema_version"] == JSON_SCHEMA_VERSION


def test_format_results_json_contract_shape_is_stable() -> None:
    results = [
        RuleResult(name="pass-rule", passed=True),
        RuleResult(
            name="fail-rule",
            passed=False,
            group="core",
            since_date="2026-01-01",
            violations=[_violation()],
        ),
    ]

    payload = format_results_json(results)

    assert payload == {
        "schema_version": JSON_SCHEMA_VERSION,
        "summary": {
            "passed": 1,
            "failed": 1,
            "warned": 0,
            "skipped": 0,
            "timed_out": 0,
            "total": 2,
        },
        "violations": {
            "total": 1,
            "new": 1,
            "suppressed": 0,
        },
        "rules": [
            {
                "name": "pass-rule",
                "status": "passed",
                "group": None,
                "since_date": None,
                "escalate_date": None,
                "policy": "error",
                "violations": [],
                "diagnostics": [],
                "allowed": [],
            },
            {
                "name": "fail-rule",
                "status": "failed",
                "group": "core",
                "since_date": "2026-01-01",
                "escalate_date": None,
                "policy": "error",
                "violations": [
                    {
                        "module": "simple_project.api",
                        "file": "simple_project/api.py",
                        "line": 1,
                        "target": "simple_project.db",
                        "import_kind": None,
                        "message": "Module 'simple_project.api' must not import 'simple_project.db'",
                        "owners": [],
                    }
                ],
                "diagnostics": [],
                "allowed": [],
            },
        ],
    }


def test_format_results_json_reports_warning_and_off_policy_statuses() -> None:
    results = [
        RuleResult(
            name="warning-rule",
            passed=False,
            warned=True,
            is_warning=True,
            policy="warning",
            violations=[_violation()],
        ),
        RuleResult(
            name="off-rule",
            passed=True,
            skipped=True,
            skip_reason="Disabled by policy",
            policy="off",
        ),
    ]

    payload = format_results_json(results)

    assert payload["summary"] == {
        "passed": 0,
        "failed": 0,
        "warned": 1,
        "skipped": 1,
        "timed_out": 0,
        "total": 2,
    }
    assert payload["rules"][0]["status"] == "warned"
    assert payload["rules"][0]["policy"] == "warning"
    assert payload["rules"][1]["status"] == "off"
    assert payload["rules"][1]["policy"] == "off"


def test_format_results_sarif_contract_shape_is_stable() -> None:
    results = [
        RuleResult(name="pass-rule", passed=True),
        RuleResult(
            name="fail-rule",
            passed=False,
            group="core",
            since_date="2026-01-01",
            violations=[_violation()],
        ),
        RuleResult(
            name="warn-rule",
            passed=False,
            violations=[_violation()],
            warned=True,
            is_warning=True,
            policy="warning",
        ),
    ]

    payload = format_results_sarif(results, project_root=Path.cwd())

    assert payload["$schema"] == SARIF_SCHEMA_URI
    assert payload["version"] == SARIF_VERSION
    run = payload["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == "archetype-py"
    assert [rule["id"] for rule in driver["rules"]] == [
        "pass-rule",
        "fail-rule",
        "warn-rule",
    ]
    fail_rule = driver["rules"][1]
    assert fail_rule["name"] == "fail-rule"
    assert fail_rule["defaultConfiguration"]["level"] == "error"
    assert fail_rule["properties"] == {
        "severity": "error",
        "policy": "error",
        "tags": ["architecture"],
        "group": "core",
        "since_date": "2026-01-01",
    }

    sarif_results = run["results"]
    assert len(sarif_results) == 2
    assert sarif_results[0]["ruleId"] == "fail-rule"
    assert sarif_results[0]["ruleIndex"] == 1
    assert sarif_results[0]["level"] == "error"
    assert sarif_results[0]["message"] == {
        "text": "fail-rule: Module 'simple_project.api' must not import 'simple_project.db'"
    }
    assert sarif_results[0]["locations"] == [
        {
            "physicalLocation": {
                "artifactLocation": {"uri": "simple_project/api.py"},
                "region": {"startLine": 1},
            },
            "logicalLocations": [
                {
                    "fullyQualifiedName": "simple_project.api",
                    "kind": "module",
                }
            ],
        }
    ]
    assert sarif_results[0]["properties"] == {
        "module": "simple_project.api",
        "target": "simple_project.db",
        "group": "core",
    }
    assert sarif_results[1]["ruleId"] == "warn-rule"
    assert sarif_results[1]["level"] == "warning"


def test_format_github_annotations_emits_error_and_warning_commands() -> None:
    violation = Violation(
        module="simple_project.api",
        file=Path("simple_project/api.py"),
        line=17,
        message="Module 'simple_project.api' must not import 'simple_project.db'",
    )
    results = [
        RuleResult(name="failing-rule", passed=False, violations=[violation]),
        RuleResult(
            name="warn-rule",
            passed=False,
            violations=[violation],
            warned=True,
            is_warning=True,
        ),
    ]

    annotations = format_github_annotations(results, project_root=Path.cwd())

    assert annotations[0].startswith(
        "::error file=simple_project/api.py,line=17,title=archetype%3A failing-rule::"
    )
    assert annotations[1].startswith(
        "::warning file=simple_project/api.py,line=17,title=archetype%3A warn-rule::"
    )


def test_format_github_annotations_escapes_reserved_characters() -> None:
    violation = Violation(
        module="simple_project.api",
        file=Path("simple_project/api.py"),
        line=3,
        message="invalid: one,two%three\nnext line",
    )
    result = RuleResult(name="rule:core,imports", passed=False, violations=[violation])

    annotations = format_github_annotations([result], project_root=Path.cwd())

    assert "title=archetype%3A rule%3Acore%2Cimports" in annotations[0]
    assert "::rule:core,imports: invalid: one,two%25three%0Anext line" in annotations[0]


@pytest.mark.parametrize("absolute", [False, True])
def test_nested_report_paths_preserve_escaping_and_json_contract(
    tmp_path: Path, absolute: bool
) -> None:
    project_root = tmp_path / "backend"
    project_root.mkdir()
    (tmp_path / "CODEOWNERS").write_text("/backend/src/ @team\n", encoding="utf-8")
    codeowners = load_codeowners(project_root, repository_root=tmp_path)
    file = Path("src/a %,.py")
    violation = Violation(
        module="src.a",
        file=project_root / file if absolute else file,
        line=7,
        message="synthetic violation",
    )
    results = [RuleResult(name="test-rule", passed=False, violations=[violation])]
    payload = format_results_json(
        results, project_root=project_root, codeowners=codeowners
    )
    [result] = payload["rules"][0]["violations"]
    assert result["file"] == file.as_posix()
    assert result["owners"] == ["@team"]
    sarif = format_results_sarif(
        results, project_root=project_root, repository_root=tmp_path, codeowners=codeowners
    )
    [result] = sarif["runs"][0]["results"]
    assert result["locations"][0]["physicalLocation"]["artifactLocation"] == {
        "uri": "backend/src/a%20%25%2C.py"
    }
    assert result["properties"]["owners"] == ["@team"]
    [annotation] = format_github_annotations(
        results, project_root=project_root, repository_root=tmp_path, codeowners=codeowners
    )
    assert "file=backend/src/a %25%2C.py,line=7," in annotation
    assert "::@team: test-rule:" in annotation


def test_nested_codeowners_ignores_local_file_without_repository_codeowners(tmp_path: Path) -> None:
    project_root = tmp_path / "backend"
    project_root.mkdir()
    (project_root / "CODEOWNERS").write_text("* @nested\n", encoding="utf-8")

    assert load_codeowners(project_root, repository_root=tmp_path).is_empty


def test_repository_codeowners_does_not_assign_external_files(tmp_path: Path) -> None:
    repository_root = tmp_path / "repo"
    project_root = repository_root / "backend"
    project_root.mkdir(parents=True)
    (repository_root / "CODEOWNERS").write_text("* @repo\n", encoding="utf-8")
    codeowners = load_codeowners(project_root, repository_root=repository_root)
    external_file = tmp_path / "unrelated.py"
    assert codeowners.owners_for(external_file) == ()
    assert codeowners.owners_for(Path("../../unrelated.py")) == ()


def test_cycle_chains_are_shown_as_paths() -> None:
    violation = Violation(
        module="myapp.a",
        file=Path("myapp/a.py"),
        line=3,
        message="myapp.a imports myapp.b imports myapp.a",
        target="myapp.b",
    )

    assert format_violation(violation) == "myapp/a.py:3 myapp.a → myapp.b → myapp.a"
    assert _violation_detail(violation) == "myapp.a → myapp.b → myapp.a"


def test_messages_that_only_start_like_a_cycle_chain_are_kept() -> None:
    violation = Violation(
        module="myapp.a",
        file=Path("myapp/a.py"),
        line=3,
        message="myapp.a imports requests, an I/O library.",
    )

    assert _violation_detail(violation) == "myapp.a imports requests, an I/O library."


@pytest.mark.parametrize("renderer", ["format", "print"])
@pytest.mark.parametrize("warned", [False, True])
@pytest.mark.parametrize("line", [0, 3])
@pytest.mark.parametrize(
    "path",
    [
        "myapp.a → myapp.b",
        "myapp.a → myapp.b → myapp.c",
        "myapp.a → myapp.b → myapp.c → myapp.d",
    ],
)
def test_reporter_shows_full_dependency_path(
    renderer: str, warned: bool, line: int, path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    violation = Violation(module="myapp.a", file=Path("myapp/a.py"), line=line, message=path)
    result = RuleResult(
        name="no-transitive-dependency",
        passed=False,
        violations=[violation],
        warned=warned,
        is_warning=warned,
    )

    output = _render_output(renderer, [result], quiet=True, capsys=capsys)

    assert path in output
    assert "<unknown>" not in output
    assert "imports " not in output
    assert ("⚠" if warned else "✗") in output
    if line:
        assert "myapp/a.py:3" in output
    else:
        # Line 0 marks a whole-file violation: the file is shown without a line.
        assert "myapp/a.py" in output
    assert format_violation(violation) == (
        f"myapp/a.py:3 {path}" if line else f"myapp/a.py {path}"
    )


def test_dependency_path_keeps_structured_report_contracts() -> None:
    path = "myapp.a → myapp.b → myapp.c"
    violation = Violation(module="myapp.a", file=Path("myapp/a.py"), line=3, message=path)
    results = [RuleResult(name="no-transitive-dependency", passed=False, violations=[violation])]

    payload = format_results_json(results)
    assert payload["schema_version"] == JSON_SCHEMA_VERSION
    assert payload["rules"][0]["violations"] == [
        {
            "module": "myapp.a",
            "file": "myapp/a.py",
            "line": 3,
            "target": "<unknown>",
            "import_kind": None,
            "message": path,
            "owners": [],
        }
    ]
    sarif_result = format_results_sarif(results, project_root=Path.cwd())["runs"][0]["results"][0]
    assert sarif_result["properties"] == {"module": "myapp.a", "target": "<unknown>"}
    assert sarif_result["message"] == {"text": f"no-transitive-dependency: {path}"}
    assert format_github_annotations(results, project_root=Path.cwd())[0].endswith(path)


@pytest.mark.parametrize("renderer", ["format", "print"])
@pytest.mark.parametrize("warned", [False, True])
@pytest.mark.parametrize(
    "message",
    [
        # A custom check about a whole module: the only quoted name is the module itself.
        "'myapp.services.big' imports 6 modules (limit 5).",
        # A naming rule: the quoted names are a class and a pattern, not modules.
        "Class 'helper' does not match pattern '[A-Z]+'.",
    ],
)
def test_reporter_shows_the_message_for_located_violations_without_an_import_target(
    renderer: str,
    warned: bool,
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import networkx as nx

    from archetype.project import Project, using_project

    graph = nx.DiGraph()
    graph.add_edge("myapp.services.big", "myapp.db")
    project = Project(graph=graph, root=Path("."), project_root=Path("."))
    violation = Violation(
        module="myapp.services.big",
        file=Path("myapp/services/big.py"),
        line=1,
        message=message,
    )
    result = RuleResult(
        name="custom-check",
        passed=False,
        violations=[violation],
        warned=warned,
        is_warning=warned,
    )

    with using_project(project):
        output = _render_output(renderer, [result], quiet=True, capsys=capsys)

    assert message in output
    assert "imports myapp.services.big" not in output
    assert "imports [A-Z]" not in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_custom_violation_message_is_shown_even_when_it_quotes_a_module(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    # A custom check without a target: the report shows its own message,
    # not "imports myapp.billing.invoice" guessed from the quoted name.
    message = "imports private name '_round' from 'myapp.billing.invoice'."
    violation = Violation(module="myapp.api", file=Path("myapp/api.py"), line=2, message=message)
    result = RuleResult(name="no-private-imports", passed=False, violations=[violation])

    output = _render_output(renderer, [result], quiet=True, capsys=capsys)

    assert "myapp/api.py:2" in output
    assert message in output
    assert "imports myapp.billing.invoice" not in output


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_whole_file_violation_shows_the_file_without_a_line(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    violation = Violation(
        module="myapp.big", file=Path("myapp/big.py"), line=0, message="420 lines (limit 400)."
    )
    result = RuleResult(name="small-modules", passed=False, violations=[violation])

    output = _render_output(renderer, [result], quiet=True, capsys=capsys)

    assert "- myapp/big.py\n" in output
    assert "420 lines (limit 400)." in output
    assert "myapp.big -> myapp.big" not in output
    assert format_violation(violation) == "myapp/big.py myapp.big: 420 lines (limit 400)."


@pytest.mark.parametrize("renderer", ["format", "print"])
def test_violation_with_a_target_reads_imports_target(
    renderer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    violation = Violation(
        module="myapp.api",
        file=Path("myapp/api.py"),
        line=1,
        message="anything",
        target="myapp.db.session",
    )
    result = RuleResult(name="api-not-db", passed=False, violations=[violation])

    output = _render_output(renderer, [result], quiet=True, capsys=capsys)

    assert "imports myapp.db.session" in output
    assert format_results_json([result])["rules"][0]["violations"][0]["target"] == (
        "myapp.db.session"
    )


def test_format_results_json_writes_file_paths_relative_to_the_project_root(
    tmp_path: Path,
) -> None:
    inside = tmp_path / "project" / "myapp" / "api.py"
    outside = tmp_path / "elsewhere" / "shared.py"
    results = [
        RuleResult(
            name="rule",
            passed=False,
            violations=[
                Violation(module="myapp.api", file=inside, line=3, message="m", target="x"),
                Violation(module="shared", file=outside, line=1, message="m", target="x"),
                Violation(
                    module="myapp.db", file=Path("myapp/db.py"), line=2, message="m", target="x"
                ),
            ],
        )
    ]

    payload = format_results_json(results, project_root=tmp_path / "project")

    files = [violation["file"] for violation in payload["rules"][0]["violations"]]
    assert files == ["myapp/api.py", outside.resolve().as_posix(), "myapp/db.py"]


def test_print_results_prints_brackets_in_names_and_messages_as_written(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Regression: rule text is not Rich markup.

    A rule error containing ``[/settings]`` used to crash the report with
    a MarkupError, and ``[v2]`` or ``[bold]`` in names were swallowed.
    """
    violation = Violation(
        module="myapp.api",
        file=Path("myapp/api.py"),
        line=1,
        message="Module 'myapp.api' must not import 'myapp.db'",
        target="myapp.db[x]",
    )
    results = [
        RuleResult(
            name="db [bold]legacy",
            passed=False,
            group="core [v2]",
            violations=[violation],
            violation_context=["Did you mean [red]?"],
        ),
        RuleResult(
            name="custom check",
            passed=False,
            group="core [v2]",
            error=ValueError("bad config at [/settings]"),
        ),
        RuleResult(
            name="soft [/yellow]",
            passed=False,
            warned=True,
            is_warning=True,
            group="core [v2]",
            error=ValueError("[/red] in a warning"),
        ),
        RuleResult(
            name="later [dim]",
            passed=False,
            skipped=True,
            skip_reason="see [/link]",
            group="core [v2]",
        ),
    ]

    print_results(results)
    output = capsys.readouterr().out

    assert "core [v2]" in output
    assert "db [bold]legacy" in output
    assert "Did you mean [red]?" in output
    assert "imports myapp.db[x]" in output
    assert "Rule error: bad config at [/settings]" in output
    assert "soft [/yellow]" in output
    assert "Rule error: [/red] in a warning" in output
    assert "later [dim] (see [/link])" in output


def test_json_explains_execution_failures_and_counts_timeouts() -> None:
    payload = format_results_json([
        RuleResult(name="crash", passed=False, error=KeyError("boom")),
        RuleResult(name="slow", passed=False, timed_out=True, timeout_seconds=0.2),
    ])

    assert payload["summary"] == {
        "passed": 0, "failed": 1, "warned": 0, "skipped": 0, "timed_out": 1, "total": 2,
    }
    crash, slow = payload["rules"]
    assert crash["error"] == {"type": "KeyError", "message": "'boom'"}
    assert slow["status"] == "timeout"
    assert slow["timeout_seconds"] == 0.2
    assert payload["violations"]["total"] == 0


def test_sarif_points_execution_failures_at_the_rules_file(tmp_path: Path) -> None:
    report = format_results_sarif(
        [
            RuleResult(name="ok", passed=True),
            RuleResult(name="crash", passed=False, error=KeyError("boom")),
            RuleResult(name="slow", passed=False, timed_out=True, timeout_seconds=0.2),
        ],
        project_root=tmp_path,
    )
    crash, slow = report["runs"][0]["results"]
    assert crash["message"]["text"] == "crash: KeyError: 'boom'"
    assert slow["message"]["text"] == "slow: timed out after 0.2s"
    for index, item in enumerate((crash, slow), start=1):
        assert item["level"] == "error"
        assert item["ruleIndex"] == index
        assert item["ruleId"] == report["runs"][0]["tool"]["driver"]["rules"][index]["id"]
        assert item["locations"] == [
            {"physicalLocation": {"artifactLocation": {"uri": "architecture.py"}}}
        ]


def test_sarif_warning_rule_crashes_warn_but_timeouts_fail(tmp_path: Path) -> None:
    results = [
        RuleResult(
            name="crash",
            passed=False,
            policy="warning",
            is_warning=True,
            warned=True,
            error=ValueError("boom"),
        ),
        RuleResult(
            name="slow",
            passed=False,
            policy="warning",
            timed_out=True,
            timeout_seconds=0.2,
        ),
    ]

    report = format_results_sarif(results, project_root=tmp_path)
    crash, slow = report["runs"][0]["results"]
    assert crash["level"] == "warning"
    assert slow["level"] == "error"


@pytest.mark.parametrize("renderer", ["format", "print"])
@pytest.mark.parametrize("quiet", [False, True])
def test_group_totals_include_hidden_rules(
    renderer: str, quiet: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    output = _render_output(renderer, _results_fixture(), quiet=quiet, capsys=capsys)
    lines = [line.strip() for line in output.splitlines()]

    assert "1 passed, 1 failed, 1 warned, 1 skipped" in lines
    assert "0 passed, 0 failed, 1 warned" in lines
    if not quiet:
        assert "1 passed, 0 failed" in lines

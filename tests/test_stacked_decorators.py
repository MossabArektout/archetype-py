"""Tests for rules that stack @warn, @since and @escalate decorators."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.analysis.models import Violation
from archetype.check import cli
from archetype.dsl import query as query_module
from archetype.rule import escalate, registry, rule, since, warn

rule_module = importlib.import_module("archetype.rule")

STACKS = [
    ("warn", "since"),
    ("since", "warn"),
    ("warn", "escalate"),
    ("escalate", "warn"),
    ("since", "escalate"),
    ("escalate", "since"),
    ("warn", "since", "escalate"),
    ("escalate", "since", "warn"),
]


@pytest.fixture(autouse=True)
def clear_registry() -> None:
    registry.clear()
    yield
    registry.clear()


@pytest.fixture(autouse=True)
def restore_current_root() -> None:
    original_root = query_module._current_root
    yield
    query_module._current_root = original_root


@pytest.mark.parametrize("order", STACKS, ids=lambda order: "-".join(order))
def test_stacked_decorators_use_registered_rule_name(
    order: tuple[str, ...],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    query_module._current_root = tmp_path
    api_file = (tmp_path / "api.py").resolve()
    api_file.write_text("import db\n", encoding="utf-8")
    monkeypatch.setattr(
        rule_module,
        "get_files_modified_after",
        lambda *_args, **_kwargs: {api_file},
    )
    violation = Violation(
        module="myapp.api",
        file=api_file,
        line=1,
        message="must not import db",
    )

    def my_function() -> None:
        exc = AssertionError("must not import db")
        setattr(exc, "violations", [violation])
        raise exc

    decorators = {
        "warn": warn,
        "since": since("2020-01-01"),
        "escalate": escalate("2099-12-13"),
    }
    func = my_function
    for name in reversed(order):
        func = decorators[name](func)
    rule("api-not-db")(func)

    results = registry.run_all()

    assert [result.name for result in results] == ["api-not-db"]
    assert results[0].error is None


@pytest.mark.parametrize(
    "decorators",
    [
        ("@warn", "@since('2020-01-01')"),
        ("@since('2020-01-01')", "@warn"),
    ],
    ids=["warn-then-since", "since-then-warn"],
)
def test_stacked_decorators_report_registered_name_in_all_formats(
    decorators: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "project"
    (project / "myapp").mkdir(parents=True)
    (project / "myapp" / "__init__.py").write_text("", encoding="utf-8")
    (project / "myapp" / "db.py").write_text("", encoding="utf-8")
    api_file = project / "myapp" / "api.py"
    api_file.write_text("import myapp.db\n", encoding="utf-8")
    (project / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule, warn, since",
                "",
                "@rule('api-not-db')",
                *decorators,
                "def my_function() -> None:",
                "    imports('myapp.api').must_not_import('myapp.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        rule_module,
        "get_files_modified_after",
        lambda *_args, **_kwargs: {api_file.resolve()},
    )
    runner = CliRunner()
    args = ["check", str(project), "--no-cache", "--quiet"]

    text_result = runner.invoke(cli, args)
    assert "api-not-db" in text_result.output
    assert "my_function" not in text_result.output

    json_result = runner.invoke(cli, [*args, "--format", "json"])
    payload = json.loads(json_result.output)
    assert [item["name"] for item in payload["rules"]] == ["api-not-db"]

    sarif_result = runner.invoke(cli, [*args, "--format", "sarif"])
    sarif = json.loads(sarif_result.output)
    assert sarif["runs"][0]["results"][0]["ruleId"] == "api-not-db"
    assert sarif["runs"][0]["tool"]["driver"]["rules"][0]["id"] == "api-not-db"

    baseline = tmp_path / "baseline.json"
    baseline_result = runner.invoke(cli, [*args, "--write-baseline", str(baseline)])
    assert baseline_result.exit_code in (0, 1)
    baseline_payload = json.loads(baseline.read_text(encoding="utf-8"))
    assert [entry["rule"] for entry in baseline_payload["violations"]] == ["api-not-db"]

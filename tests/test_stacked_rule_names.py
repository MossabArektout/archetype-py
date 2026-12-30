"""Registered names remain stable across decorator combinations and reports."""

from itertools import permutations
from pathlib import Path

import pytest

from archetype.analysis.models import Violation, fail
from archetype.baseline import build_baseline_payload
from archetype.reporter import format_results, format_results_json, format_results_sarif
from archetype.rule import escalate, registry, rule, since, warn

DECORATORS = {
    "warn": warn,
    "since": since("2025-01-01"),
    "escalate": escalate("2099-01-01"),
}
STACKS = [stack for size in (1, 2, 3) for stack in permutations(DECORATORS, size)]


@pytest.mark.parametrize("stack", STACKS)
@pytest.mark.parametrize("passing", [False, True])
def test_stacked_decorators_keep_registered_name(
    stack, passing, tmp_path: Path
) -> None:
    registry.clear()
    try:

        def function_name():
            if not passing:
                fail(
                    [
                        Violation(
                            module="app.api",
                            file=tmp_path / "api.py",
                            line=1,
                            message="blocked",
                        )
                    ]
                )

        decorated = function_name
        for name in reversed(stack):
            decorated = DECORATORS[name](decorated)
        rule("api-not-db")(decorated)
        results = registry.run_all()
        assert results[0].name == "api-not-db"
        assert "api-not-db" in format_results(results)
        assert format_results_json(results)["rules"][0]["name"] == "api-not-db"
        sarif = format_results_sarif(results, project_root=tmp_path)
        assert sarif["runs"][0]["tool"]["driver"]["rules"][0]["id"] == "api-not-db"
        if results[0].violations:
            payload = build_baseline_payload(results, tmp_path)
            assert payload["violations"][0]["rule"] == "api-not-db"
    finally:
        registry.clear()

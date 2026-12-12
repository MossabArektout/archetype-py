"""Matching a saved baseline against the next run."""

from dataclasses import replace
from pathlib import Path

import pytest

from archetype.analysis.models import RuleResult, Violation
from archetype.baseline import (
    ViolationCounts,
    apply_baseline,
    build_baseline_payload,
    load_baseline,
    write_baseline,
)


def test_baseline_matches_the_import_not_its_location_or_wording(tmp_path: Path) -> None:
    original = Violation("shop.api", Path("api.py"), 4, "disallowed dependency", target="shop.db")
    rule = RuleResult("layers", passed=False, violations=[original])
    path = tmp_path / "baseline.json"
    write_baseline(path, build_baseline_payload([rule], tmp_path))

    moved = replace(original, line=8, file=Path("src/api.py"), message="wrong layer")
    other_source = replace(original, module="shop.web")
    other_target = replace(original, target="shop.io")
    same_rule = replace(rule, violations=[other_source, other_target, moved])
    other_rule = RuleResult("other", passed=False, violations=[original])
    counts = apply_baseline([other_rule, same_rule], load_baseline(path), tmp_path)

    assert counts == ViolationCounts(total=4, new=3, suppressed=1)
    assert same_rule.suppressed_violations == [moved]
    assert same_rule.violations == [other_source, other_target]
    assert other_rule.violations == [original]


@pytest.mark.parametrize(
    "original",
    [
        Violation("shop.api", Path("api.py"), 4, "missing handler"),
        # Two cycles may start with the same edge but have different paths.
        Violation(
            "a",
            Path("a.py"),
            4,
            "a imports b imports a",
            edge_files=(Path("a.py"), Path("b.py")),
            target="b",
        ),
    ],
)
def test_baseline_keeps_distinct_messages_without_a_single_import(
    tmp_path: Path, original: Violation
) -> None:
    rule = RuleResult("check", passed=False, violations=[original])
    path = tmp_path / "baseline.json"
    write_baseline(path, build_baseline_payload([rule], tmp_path))
    different = replace(original, message="different finding")
    # Unlike an old snapshot, a new targetless entry is not an import.
    direct = replace(original, edge_files=(), target="db")
    moved = replace(original, line=12)
    rule.violations = [different, direct, moved]

    counts = apply_baseline([rule], load_baseline(path), tmp_path)

    assert counts == ViolationCounts(total=3, new=2, suppressed=1)
    assert rule.violations == [different, direct]
    assert rule.suppressed_violations == [moved]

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


def test_baseline_matches_a_fingerprinted_finding_by_its_fingerprint(tmp_path: Path) -> None:
    original = Violation(
        "a",
        Path("a.py"),
        1,
        "a imports b imports a",
        edge_files=(Path("a.py"), Path("b.py")),
        target="b",
        fingerprint="a, b, c",
    )
    rule = RuleResult("no-cycles", passed=False, violations=[original])
    path = tmp_path / "baseline.json"
    write_baseline(path, build_baseline_payload([rule], tmp_path))

    # Same group, shown through another cycle from another module.
    reshown = replace(
        original, module="c", file=Path("c.py"), message="c imports a imports c", target="a"
    )
    grown = replace(original, fingerprint="a, b, c, d")
    unkeyed = replace(original, fingerprint=None)
    same_rule = replace(rule, violations=[grown, unkeyed, reshown])
    counts = apply_baseline([same_rule], load_baseline(path), tmp_path)

    assert counts == ViolationCounts(total=3, new=2, suppressed=1)
    assert same_rule.suppressed_violations == [reshown]
    assert same_rule.violations == [grown, unkeyed]


def test_baseline_writes_a_fingerprint_only_when_the_finding_has_one(tmp_path: Path) -> None:
    keyed = Violation("a", Path("a.py"), 1, "a imports b imports a", fingerprint="a, b")
    plain = Violation("shop.api", Path("api.py"), 4, "missing handler")
    payload = build_baseline_payload(
        [RuleResult("check", passed=False, violations=[keyed, plain])], tmp_path
    )

    entries = {entry["module"]: entry for entry in payload["violations"]}
    assert entries["a"]["fingerprint"] == "a, b"
    assert "fingerprint" not in entries["shop.api"]


def test_baseline_rejects_a_fingerprint_that_is_not_a_string(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(
        '{"version": 1, "violations": [{"rule": "r", "group": null, "since_date": null,'
        ' "module": "a", "target": null, "file": "a.py", "line": 1, "message": "m",'
        ' "fingerprint": 3}]}',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="'fingerprint' must be a string or null"):
        load_baseline(path)


@pytest.mark.parametrize("legacy_without_target", [False, True])
def test_baseline_matches_fingerprinted_finding_against_pre_fingerprint_snapshot(
    tmp_path: Path, legacy_without_target: bool
) -> None:
    """Snapshots written before a rule set a fingerprint keep suppressing unchanged findings."""
    entry: dict[str, object] = {
        "rule": "api-not-db",
        "group": None,
        "since_date": None,
        "module": "myapp.api",
        "file": "myapp/api.py",
        "line": 1,
        "message": "myapp.api → myapp.service → myapp.old → myapp.db",
    }
    if not legacy_without_target:
        entry["target"] = None
    path = tmp_path / "baseline.json"
    write_baseline(path, {"version": 1, "violations": [entry]})

    unchanged = Violation(
        "myapp.api",
        Path("myapp/api.py"),
        4,
        "myapp.api → myapp.service → myapp.old → myapp.db",
        edge_files=(Path("myapp/api.py"), Path("myapp/service.py"), Path("myapp/old.py")),
        target="myapp.db",
        fingerprint="myapp.api → myapp.db",
    )
    other_source = replace(
        unchanged,
        module="myapp.web",
        file=Path("myapp/web.py"),
        message="myapp.web → myapp.service → myapp.old → myapp.db",
        fingerprint="myapp.web → myapp.db",
    )
    other_target = replace(
        unchanged,
        message="myapp.api → myapp.service → myapp.old → myapp.cache",
        target="myapp.cache",
        fingerprint="myapp.api → myapp.cache",
    )
    rule = RuleResult(
        "api-not-db",
        passed=False,
        violations=[other_source, other_target, unchanged],
    )

    counts = apply_baseline([rule], load_baseline(path), tmp_path)

    assert counts == ViolationCounts(total=3, new=2, suppressed=1)
    assert rule.suppressed_violations == [unchanged]
    assert rule.violations == [other_source, other_target]

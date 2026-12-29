"""Baseline snapshot and suppression helpers for legacy violations."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from archetype.analysis.files import write_atomically
from archetype.analysis.models import RuleResult, Violation

BASELINE_VERSION = 1

_BaselineKey = tuple[str | None, ...]


@dataclass(frozen=True)
class ViolationCounts:
    """Counts describing baseline suppression outcome."""

    total: int
    new: int
    suppressed: int


def _normalize_violation_file(file: Path, project_root: Path) -> str:
    resolved_root = project_root.resolve()
    resolved_file = (project_root / file).resolve() if not file.is_absolute() else file.resolve()
    try:
        return resolved_file.relative_to(resolved_root).as_posix()
    except ValueError:
        return resolved_file.as_posix()


def _import_target(violation: Violation) -> str | None:
    # A path is not identified by a single edge: two cycles can start with
    # the same import. Keep the full diagnostic for those and for non-imports.
    return None if violation.edge_files else violation.target


def _violation_key(
    prefix: _BaselineKey, target: str | None, file: str, message: str
) -> _BaselineKey:
    if target is not None:
        return (*prefix, target)
    return (*prefix, None, file, message)


def _fingerprint_key(
    rule: str, group: str | None, since_date: str | None, fingerprint: str
) -> _BaselineKey:
    # The module, file and message are left out: a fingerprinted finding is
    # the same finding while they change. The None padding keeps this key
    # apart from the other shapes.
    return (rule, group, since_date, None, None, None, None, fingerprint)


def _baseline_keys(
    result: RuleResult,
    violation: Violation,
    prefix: _BaselineKey,
    file: str,
) -> tuple[_BaselineKey, ...]:
    """Candidate keys in lookup order, from newest snapshot shape to oldest.

    Falling back when a violation has a fingerprint lets snapshots written
    before a rule started setting one keep matching unchanged findings; entries
    that do record a fingerprint are indexed only under ``_fingerprint_key``.
    """
    violation_key = _violation_key(
        prefix, _import_target(violation), file, violation.message
    )
    legacy_key = (*prefix, file, violation.message)
    if violation.fingerprint is not None:
        return (
            _fingerprint_key(
                result.name, result.group, result.since_date, violation.fingerprint
            ),
            violation_key,
            legacy_key,
        )
    return (violation_key, legacy_key)


def build_baseline_payload(results: list[RuleResult], project_root: Path) -> Mapping[str, Any]:
    """Build a JSON-serializable baseline payload from current violations."""
    entries: list[dict[str, Any]] = []
    for result in results:
        if result.skipped or result.error is not None:
            continue
        for violation in result.violations:
            entry: dict[str, Any] = {
                "rule": result.name,
                "group": result.group,
                "since_date": result.since_date,
                "module": violation.module,
                "target": _import_target(violation),
                "file": _normalize_violation_file(violation.file, project_root),
                "line": violation.line,
                "message": violation.message,
            }
            if violation.fingerprint is not None:
                entry["fingerprint"] = violation.fingerprint
            entries.append(entry)

    entries.sort(
        key=lambda item: (
            item["rule"],
            item["group"] or "",
            item["since_date"] or "",
            item["module"],
            item["file"],
            item["line"],
            item["message"],
            item["target"] or "",
            item.get("fingerprint") or "",
        )
    )
    return {"version": BASELINE_VERSION, "violations": entries}


def write_baseline(path: Path, payload: Mapping[str, Any]) -> None:
    """Write baseline JSON to disk, so an interrupted write keeps the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomically(path, json.dumps(payload, ensure_ascii=False, indent=2))


def _coerce_str(value: Any, field_name: str, index: int) -> str:
    if not isinstance(value, str):
        raise ValueError(
            f"Invalid baseline violation at index {index}: '{field_name}' must be a string."
        )
    return value


def _coerce_optional_str(value: Any, field_name: str, index: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"Invalid baseline violation at index {index}: '{field_name}' must be a string or null."
        )
    return value


def _coerce_int(value: Any, field_name: str, index: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"Invalid baseline violation at index {index}: '{field_name}' must be an integer."
        )
    return value


def load_baseline(path: Path) -> Counter[_BaselineKey]:
    """Load baseline JSON and return a counter keyed by normalized violations."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid baseline JSON at {path}: {exc}") from exc

    if not isinstance(raw, Mapping):
        raise ValueError(f"Invalid baseline format at {path}: expected JSON object.")

    violations = raw.get("violations")
    if not isinstance(violations, list):
        raise ValueError(
            f"Invalid baseline format at {path}: missing or invalid 'violations' array."
        )

    counter: Counter[_BaselineKey] = Counter()
    for index, entry in enumerate(violations):
        if not isinstance(entry, Mapping):
            raise ValueError(f"Invalid baseline violation at index {index}: expected object.")
        prefix = (
            _coerce_str(entry.get("rule"), "rule", index),
            _coerce_optional_str(entry.get("group"), "group", index),
            _coerce_optional_str(entry.get("since_date"), "since_date", index),
            _coerce_str(entry.get("module"), "module", index),
        )
        target = _coerce_optional_str(entry.get("target"), "target", index)
        file = _coerce_str(entry.get("file"), "file", index)
        _coerce_int(entry.get("line"), "line", index)
        message = _coerce_str(entry.get("message"), "message", index)
        fingerprint = _coerce_optional_str(entry.get("fingerprint"), "fingerprint", index)
        if fingerprint is not None:
            key = _fingerprint_key(prefix[0], prefix[1], prefix[2], fingerprint)
        elif "target" in entry:
            key = _violation_key(prefix, target, file, message)
        else:
            # Legacy snapshots make no distinction between direct imports
            # and other diagnostics. Do not try to parse a target from prose.
            key = (*prefix, file, message)
        counter[key] += 1
    return counter


def apply_baseline(
    results: list[RuleResult],
    baseline_counter: Counter[_BaselineKey],
    project_root: Path,
) -> ViolationCounts:
    """Suppress baseline violations in-place and return violation counts."""
    total = 0
    new = 0
    suppressed = 0

    for result in results:
        if result.skipped or result.error is not None:
            continue
        if not result.violations:
            continue

        remaining: list[Violation] = []
        hidden: list[Violation] = []
        for violation in result.violations:
            total += 1
            prefix = (result.name, result.group, result.since_date, violation.module)
            file = _normalize_violation_file(violation.file, project_root)
            matched_key = next(
                (
                    key
                    for key in _baseline_keys(result, violation, prefix, file)
                    if baseline_counter[key] > 0
                ),
                None,
            )
            if matched_key is not None:
                baseline_counter[matched_key] -= 1
                suppressed += 1
                hidden.append(violation)
            else:
                new += 1
                remaining.append(violation)

        result.violations = remaining
        if hidden:
            result.suppressed_violations.extend(hidden)
        if not remaining:
            result.passed = True
            result.warned = False

    return ViolationCounts(total=total, new=new, suppressed=suppressed)

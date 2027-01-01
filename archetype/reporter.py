"""Shared formatting and output utilities for Archetype rule results."""

from __future__ import annotations

import re
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import quote

from rich.console import Console

from archetype.analysis.codeowners import Codeowners
from archetype.analysis.imports import IMPORT_KIND_LAZY
from archetype.analysis.models import AllowedImport, RuleResult, Violation
from archetype.baseline import ViolationCounts

# 3: `file` paths are relative to the project root (they were absolute in 2).
JSON_SCHEMA_VERSION = 3
SARIF_SCHEMA_URI = "https://json.schemastore.org/sarif-2.1.0.json"
SARIF_VERSION = "2.1.0"


def _extract_target(violation: Violation) -> str:
    if violation.target:
        return violation.target
    # Violations built before Violation.target existed: recover the target
    # from the message formats the built-in rules use.
    for pattern in (
        r"found import to '([^']+)'",
        r"imports protected module '([^']+)'",
        r"imports disallowed module '([^']+)'",
        r"imports '([^']+)'",
    ):
        match = re.search(pattern, violation.message)
        if match:
            return match.group(1)
    # Cycle chains ("a imports b imports a") point at the a -> b edge.
    match = re.match(r"[\w.]+ imports ([\w.]+)", violation.message)
    if match:
        return match.group(1)
    return "<unknown>"


_CYCLE_CHAIN = re.compile(r"[\w.]+(?: imports [\w.]+)+")


def _dependency_path(violation: Violation) -> str | None:
    message = violation.message
    # must_not_depend_on() records the complete path from the source module.
    if message.startswith(f"{violation.module} → "):
        return message
    # no_cycles() records the chain as "a imports b imports a". Show it as a
    # path; the stored message stays the same, so baselines still match.
    if message.startswith(f"{violation.module} imports ") and _CYCLE_CHAIN.fullmatch(message):
        return message.replace(" imports ", " → ")
    return None


def _import_kind_note(violation: Violation) -> str:
    """Text that marks a function-level import, or nothing for any other violation."""
    if violation.import_kind != IMPORT_KIND_LAZY:
        return ""
    # The location of a chain or a cycle is that of its first import; the
    # others can be of another kind.
    if _dependency_path(violation) is not None:
        return " (first import is inside a function)"
    return " (inside a function)"


def _violation_detail(violation: Violation) -> str:
    """The line shown under a violation's location in text output.

    Violations about one import (``Violation.target`` set) read
    "imports <target>". Violations without a target, such as naming rules
    and most custom checks, show their own message. An import inside a
    function is marked as such.
    """
    note = _import_kind_note(violation)
    dependency_path = _dependency_path(violation)
    if dependency_path is not None:
        return f"{dependency_path}{note}"
    target = violation.target
    if not target or target == violation.module:
        return f"{violation.message}{note}"
    return f"imports {target}{note}"


def format_violation(violation: Violation) -> str:
    """Format a violation into a concise, actionable message."""
    location = _violation_location(violation)
    note = _import_kind_note(violation)
    dependency_path = _dependency_path(violation)
    if dependency_path is not None:
        path = f"{dependency_path}{note}"
        return f"{location} {path}" if location is not None else path
    subject = violation.module
    if violation.target and violation.target != violation.module:
        subject = f"{violation.module} -> {violation.target}"
    if location is not None:
        return f"{location} {subject}: {violation.message}{note}"
    return f"{subject}: {violation.message}{note}"


def _relative_violation_path(
    violation: Violation,
    *,
    project_root: Path | None = None,
) -> Path | None:
    file_value = str(violation.file)
    if file_value in {"", "<unknown>"}:
        return None

    raw_file = Path(file_value)
    file_path = raw_file.resolve() if raw_file.is_absolute() else raw_file
    display_path = file_path

    resolved_root = project_root
    if resolved_root is None:
        try:
            from archetype.project import get_current_project

            current = get_current_project()
            resolved_root = (
                (current.project_root or current.root) if current is not None else None
            )
        except Exception:  # noqa: BLE001
            resolved_root = None

    try:
        if resolved_root is not None:
            display_path = file_path.relative_to(Path(resolved_root).resolve())
        elif file_path.is_absolute():
            display_path = file_path.relative_to(Path.cwd().resolve())
    except Exception:  # noqa: BLE001
        display_path = raw_file

    return display_path


def _violation_location(violation: Violation) -> str | None:
    if str(violation.file) in {"", "<unknown>"}:
        return None

    display_path = _relative_violation_path(violation)
    if display_path is None:
        return None

    # Line 0 marks a violation about a whole file (a fan-in limit, a naming
    # rule): show the file without a line number.
    if violation.line <= 0:
        return display_path.as_posix()
    return f"{display_path.as_posix()}:{violation.line}"


def _violation_owners(
    violation: Violation,
    codeowners: Codeowners | None,
    *,
    project_root: Path | None = None,
) -> tuple[str, ...]:
    if codeowners is None or codeowners.is_empty:
        return ()
    relative_path = _relative_violation_path(violation, project_root=project_root)
    if relative_path is None:
        return ()
    return codeowners.owners_for(relative_path.as_posix())


def _format_rule_name(result: RuleResult) -> str:
    if result.since_date:
        return f"{result.name} (since {result.since_date})"
    if result.escalate_date:
        return f"{result.name} (warn until {result.escalate_date})"
    return result.name


def _group_results(results: list[RuleResult]) -> list[tuple[str | None, list[RuleResult]]]:
    grouped: OrderedDict[str | None, list[RuleResult]] = OrderedDict()
    for result in results:
        grouped.setdefault(result.group, []).append(result)

    ordered_keys: list[str | None] = []
    if None in grouped:
        ordered_keys.append(None)
    ordered_keys.extend(key for key in grouped if key is not None)
    return [(key, grouped[key]) for key in ordered_keys]


def _group_passed(results: list[RuleResult]) -> int:
    return sum(1 for result in results if result.passed and not result.skipped)


def _group_failed(results: list[RuleResult]) -> int:
    return sum(
        1 for result in results if not result.passed and not result.warned and not result.timed_out
    )


def _group_timed_out(results: list[RuleResult]) -> int:
    return sum(1 for result in results if result.timed_out)


def _format_timeout_seconds(timeout_seconds: float | None) -> str:
    if timeout_seconds is None:
        return "<unknown>s"
    numeric = float(timeout_seconds)
    if numeric.is_integer():
        return f"{int(numeric)}s"
    return f"{numeric:g}s"


def _violation_lines(
    result: RuleResult,
    codeowners: Codeowners | None = None,
) -> list[str]:
    lines: list[str] = []
    for context_line in result.violation_context:
        lines.append(f"    {context_line}")
    for violation in result.violations:
        location = _violation_location(violation)
        if location is not None:
            lines.append(f"    - {location}")
            detail = _violation_detail(violation)
            lines.append(f"        {detail}")
        else:
            lines.append(f"    - {format_violation(violation)}")
        owners = _violation_owners(violation, codeowners)
        if owners:
            lines.append(f"        owner: {', '.join(owners)}")
    return lines


def _allowed_location(allowed: AllowedImport) -> str | None:
    return _violation_location(
        Violation(module=allowed.module, file=allowed.file, line=allowed.line, message="")
    )


def _allowed_lines(result: RuleResult) -> list[str]:
    """Lines listing the imports an ``Allow`` exception permitted, with reasons."""
    lines: list[str] = []
    for allowed in result.allowed_imports:
        location = _allowed_location(allowed)
        subject = f"{allowed.module} -> {allowed.target}"
        lines.append(f"    allowed: {location} {subject}" if location else f"    allowed: {subject}")
        lines.append(f"        reason: {allowed.reason}")
    return lines


def _should_render_result(result: RuleResult, quiet: bool) -> bool:
    if not quiet:
        return True
    if result.skipped:
        return False
    return not (result.passed and not result.warned)


def _filtered_group_results(
    group_results: list[RuleResult],
    quiet: bool,
) -> list[RuleResult]:
    if not quiet:
        return group_results
    return [result for result in group_results if _should_render_result(result, quiet=True)]


def format_results(
    results: list[RuleResult],
    quiet: bool = False,
    *,
    codeowners: Codeowners | None = None,
) -> str:
    """Build a complete plain-text report for rule execution results."""
    lines: list[str] = []
    skipped = sum(1 for result in results if result.skipped)
    warned = sum(1 for result in results if result.warned)
    timed_out = sum(1 for result in results if result.timed_out)
    passed = sum(1 for result in results if result.passed and not result.skipped)
    failed = len(results) - passed - warned - skipped - timed_out

    rendered_sections = 0
    for group_name, group_results in _group_results(results):
        visible_group_results = _filtered_group_results(group_results, quiet)
        if quiet and group_name is not None and not visible_group_results:
            continue

        if rendered_sections > 0:
            lines.append("")
        section_name = "General" if group_name is None else group_name
        lines.append(section_name)
        lines.append("=" * len(section_name))

        for result in visible_group_results:
            if result.skipped:
                line = f"  — {result.name}"
                if result.skip_reason:
                    line += f" ({result.skip_reason})"
                lines.append(line)
                continue
            if result.timed_out:
                lines.append(
                    f"  ⏱ {_format_rule_name(result)} "
                    f"(timed out after {_format_timeout_seconds(result.timeout_seconds)})"
                )
                continue

            if result.is_warning:
                symbol = "⚠"
            else:
                symbol = "✓" if result.passed else "✗"
            lines.append(f"  {symbol} {_format_rule_name(result)}")
            if result.warned:
                lines.extend(_violation_lines(result, codeowners))
                if result.error is not None:
                    lines.append(f"    - Rule error: {result.error}")
            elif not result.passed:
                lines.extend(_violation_lines(result, codeowners))
                if result.error is not None:
                    lines.append(f"    - Rule error: {result.error}")
            if not quiet:
                lines.extend(_allowed_lines(result))

        timeout_segment = ""
        group_timed_out = _group_timed_out(visible_group_results)
        if group_timed_out > 0:
            label = "timeout" if group_timed_out == 1 else "timeouts"
            timeout_segment = f", {group_timed_out} {label}"
        lines.append(
            f"  {_group_passed(visible_group_results)} passed, "
            f"{_group_failed(visible_group_results)} failed{timeout_segment}"
        )
        rendered_sections += 1

    timeout_summary = ""
    if timed_out > 0:
        label = "timeout" if timed_out == 1 else "timeouts"
        timeout_summary = f", {timed_out} {label}"
    lines.append(
        f"Summary: {passed} passed, {failed} failed, {warned} warned, {skipped} skipped"
        f"{timeout_summary}, {len(results)} total rules."
    )
    return "\n".join(lines)


def _result_status(result: RuleResult) -> str:
    if result.policy == "off":
        return "off"
    if result.skipped:
        return "skipped"
    if getattr(result, "timed_out", False):
        return "timeout"
    if result.warned:
        return "warned"
    if result.passed:
        return "passed"
    return "failed"


def _violation_counts(results: list[RuleResult]) -> ViolationCounts:
    total = 0
    suppressed = 0
    for result in results:
        if result.skipped or result.error is not None:
            continue
        total += len(result.violations) + len(result.suppressed_violations)
        suppressed += len(result.suppressed_violations)
    return ViolationCounts(total=total, new=total - suppressed, suppressed=suppressed)


def _json_file_path(file: object, project_root: Path | None) -> str | None:
    """Return a report ``file`` value: relative to the project root, with forward slashes.

    A file outside the project root, or any file when no root is known,
    keeps the path it was recorded with.
    """
    file_value = str(file)
    if file_value in {"", "<unknown>"}:
        return None
    file_path = Path(file_value)
    if project_root is not None and file_path.is_absolute():
        try:
            file_path = file_path.resolve().relative_to(project_root.resolve())
        except ValueError:
            pass
    return file_path.as_posix()


def _execution_details(result: RuleResult) -> dict[str, object]:
    if result.timed_out:
        return {"timeout_seconds": result.timeout_seconds}
    if result.error is not None:
        return {"error": {"type": type(result.error).__name__, "message": str(result.error)}}
    return {}


def format_results_json(
    results: list[RuleResult],
    *,
    violation_counts: ViolationCounts | None = None,
    scope: Mapping[str, object] | None = None,
    codeowners: Codeowners | None = None,
    project_root: Path | None = None,
) -> Mapping[str, object]:
    """Build a JSON-serializable report for rule execution results.

    ``file`` paths are written relative to ``project_root``. Without it, the
    root of the project rules are running against is used, if there is one.
    """
    if project_root is None:
        from archetype.project import get_current_project

        current = get_current_project()
        if current is not None:
            project_root = current.project_root or current.root
    skipped = sum(1 for result in results if result.skipped)
    warned = sum(1 for result in results if result.warned)
    timed_out = sum(1 for result in results if result.timed_out)
    passed = sum(1 for result in results if result.passed and not result.skipped)
    failed = len(results) - passed - warned - skipped - timed_out
    counts = violation_counts or _violation_counts(results)

    payload: dict[str, object] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "summary": {
            "passed": passed,
            "failed": failed,
            "warned": warned,
            "skipped": skipped,
            "timed_out": timed_out,
            "total": len(results),
        },
        "violations": {
            "total": counts.total,
            "new": counts.new,
            "suppressed": counts.suppressed,
        },
        "rules": [
            {
                "name": result.name,
                "status": _result_status(result),
                **_execution_details(result),
                "group": result.group,
                "since_date": result.since_date,
                "escalate_date": result.escalate_date,
                "policy": result.policy,
                "violations": [
                    {
                        "module": violation.module,
                        "file": _json_file_path(violation.file, project_root),
                        "line": violation.line,
                        "target": _extract_target(violation),
                        "import_kind": violation.import_kind,
                        "message": violation.message,
                        "owners": list(
                            _violation_owners(violation, codeowners, project_root=project_root)
                        ),
                    }
                    for violation in result.violations
                ],
                "diagnostics": list(result.violation_context),
                "allowed": [
                    {
                        "module": allowed.module,
                        "file": _json_file_path(allowed.file, project_root),
                        "line": allowed.line,
                        "target": allowed.target,
                        "reason": allowed.reason,
                    }
                    for allowed in result.allowed_imports
                ],
            }
            for result in results
        ],
    }
    if scope is not None:
        payload["scope"] = dict(scope)
    return payload


def _sarif_level(result: RuleResult) -> str:
    if result.policy == "off" or result.skipped:
        return "none"
    if result.warned or result.is_warning or result.policy == "warning":
        return "warning"
    return "error"


def _sarif_rule_properties(result: RuleResult) -> dict[str, object]:
    properties: dict[str, object] = {
        "severity": _sarif_level(result),
        "policy": result.policy,
        "tags": ["architecture"],
    }
    if result.group is not None:
        properties["group"] = result.group
    if result.since_date is not None:
        properties["since_date"] = result.since_date
    if result.escalate_date is not None:
        properties["escalate_date"] = result.escalate_date
    return properties


def _sarif_rule(result: RuleResult) -> dict[str, object]:
    description = f"Archetype architecture rule '{result.name}'."
    if result.group is not None:
        description += f" Group: {result.group}."

    return {
        "id": result.name,
        "name": result.name,
        "shortDescription": {"text": result.name},
        "fullDescription": {"text": description},
        "defaultConfiguration": {"level": _sarif_level(result)},
        "properties": _sarif_rule_properties(result),
    }


def _report_file_path(
    file: Path, project_root: Path, repository_root: Path | None = None
) -> Path:
    """Location used by GitHub, not by project-relative JSON or baselines."""
    if str(file) in {"", "<unknown>"}:
        return file
    if not file.is_absolute() and repository_root is None:
        return file
    file_path = (project_root / file).resolve()
    root = (repository_root or project_root).resolve()
    try:
        return file_path.relative_to(root)
    except ValueError:
        return file_path


def _sarif_artifact_uri(
    violation: Violation, project_root: Path, repository_root: Path | None = None
) -> str | None:
    if str(violation.file) in {"", "<unknown>"}:
        return None
    file_path = _report_file_path(Path(violation.file), project_root, repository_root)
    return quote(file_path.as_posix(), safe="/._-~")


def _sarif_location(
    violation: Violation,
    *,
    project_root: Path,
    repository_root: Path | None = None,
) -> dict[str, object] | None:
    artifact_uri = _sarif_artifact_uri(violation, project_root, repository_root)
    if artifact_uri is None:
        return None

    physical_location: dict[str, object] = {
        "artifactLocation": {"uri": artifact_uri},
    }
    if violation.line > 0:
        physical_location["region"] = {"startLine": violation.line}

    return {
        "physicalLocation": physical_location,
        "logicalLocations": [
            {
                "fullyQualifiedName": violation.module,
                "kind": "module",
            }
        ],
    }


def _sarif_result_properties(
    result: RuleResult,
    violation: Violation,
    *,
    codeowners: Codeowners | None = None,
    project_root: Path | None = None,
) -> dict[str, object]:
    properties: dict[str, object] = {
        "module": violation.module,
        "target": _extract_target(violation),
    }
    if result.group is not None:
        properties["group"] = result.group
    owners = _violation_owners(violation, codeowners, project_root=project_root)
    if owners:
        properties["owners"] = list(owners)
    return properties


def _sarif_allowed_result(
    result: RuleResult,
    allowed: AllowedImport,
    *,
    rule_index: int,
    project_root: Path,
    repository_root: Path | None = None,
) -> dict[str, object]:
    """A SARIF result for an allowed import, marked as an accepted suppression.

    Code scanning tools show suppressed results as dismissed rather than as
    open alerts, and keep the reason as the justification.
    """
    sarif_result: dict[str, object] = {
        "ruleId": result.name,
        "ruleIndex": rule_index,
        "level": _sarif_level(result),
        "kind": "fail",
        "message": {
            "text": (
                f"{result.name}: '{allowed.module}' imports '{allowed.target}' "
                f"(allowed: {allowed.reason})"
            )
        },
        "suppressions": [
            {"kind": "inSource", "status": "accepted", "justification": allowed.reason}
        ],
        "properties": {"module": allowed.module, "target": allowed.target},
    }
    location = _sarif_location(
        Violation(module=allowed.module, file=allowed.file, line=allowed.line, message=""),
        project_root=project_root,
        repository_root=repository_root,
    )
    if location is not None:
        sarif_result["locations"] = [location]
    return sarif_result


def format_results_sarif(
    results: list[RuleResult],
    *,
    project_root: Path,
    repository_root: Path | None = None,
    scope: Mapping[str, object] | None = None,
    codeowners: Codeowners | None = None,
) -> Mapping[str, object]:
    """Build a SARIF 2.1.0 report for rule execution results."""
    rule_index_by_id: dict[str, int] = {}
    rules: list[dict[str, object]] = []

    for result in results:
        if result.name in rule_index_by_id:
            continue
        rule_index_by_id[result.name] = len(rules)
        rules.append(_sarif_rule(result))

    sarif_results: list[dict[str, object]] = []
    for result in results:
        if result.skipped:
            continue
        sarif_results.extend(
            _sarif_allowed_result(
                result,
                allowed,
                rule_index=rule_index_by_id[result.name],
                project_root=project_root,
                repository_root=repository_root,
            )
            for allowed in result.allowed_imports
        )
        if result.passed:
            continue

        # GitHub Code Scanning requires a location even when the rule itself failed.
        if result.timed_out or result.error is not None:
            reason = (
                f"timed out after {_format_timeout_seconds(result.timeout_seconds)}"
                if result.timed_out
                else f"{type(result.error).__name__}: {result.error}"
            )
            rules_path = _report_file_path(
                Path("architecture.py"), project_root, repository_root
            )
            sarif_results.append({
                "ruleId": result.name,
                "ruleIndex": rule_index_by_id[result.name],
                "level": "error" if result.timed_out else _sarif_level(result),
                "kind": "fail",
                "message": {"text": f"{result.name}: {reason}"},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {
                                "uri": quote(rules_path.as_posix(), safe="/._-~")
                            }
                        }
                    }
                ],
                "properties": _execution_details(result),
            })

        for violation in result.violations:
            sarif_result: dict[str, object] = {
                "ruleId": result.name,
                "ruleIndex": rule_index_by_id[result.name],
                "level": _sarif_level(result),
                "kind": "fail",
                "message": {"text": f"{result.name}: {violation.message}"},
                "properties": _sarif_result_properties(
                    result,
                    violation,
                    codeowners=codeowners,
                    project_root=project_root,
                ),
            }
            location = _sarif_location(
                violation, project_root=project_root, repository_root=repository_root
            )
            if location is not None:
                sarif_result["locations"] = [location]
            sarif_results.append(sarif_result)

    run: dict[str, object] = {
        "tool": {
            "driver": {
                "name": "archetype-py",
                "informationUri": "https://github.com/MossabArektout/archetype-py",
                "rules": rules,
            }
        },
        "results": sarif_results,
    }
    if scope is not None:
        run["properties"] = {"scope": dict(scope)}

    return {
        "$schema": SARIF_SCHEMA_URI,
        "version": SARIF_VERSION,
        "runs": [run],
    }


def _github_escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _github_escape_property(value: str) -> str:
    escaped = _github_escape_data(value)
    return escaped.replace(":", "%3A").replace(",", "%2C")


def format_github_annotations(
    results: list[RuleResult],
    *,
    project_root: Path,
    repository_root: Path | None = None,
    codeowners: Codeowners | None = None,
) -> list[str]:
    """Build GitHub Actions workflow annotation commands for rule violations."""
    annotations: list[str] = []

    for result in results:
        if result.skipped or result.passed:
            continue
        if not result.violations and result.error is None:
            continue

        level = "warning" if result.warned else "error"
        title = _github_escape_property(f"archetype: {result.name}")

        if result.error is not None and not result.violations:
            message = _github_escape_data(f"{result.name}: Rule error: {result.error}")
            annotations.append(f"::{level} title={title}::{message}")
            continue

        for violation in result.violations:
            file_path = _report_file_path(
                Path(violation.file), project_root, repository_root
            )
            line = violation.line if violation.line > 0 else 1
            file_prop = _github_escape_property(file_path.as_posix())
            owners = _violation_owners(violation, codeowners, project_root=project_root)
            owner_prefix = f"{', '.join(owners)}: " if owners else ""
            message = _github_escape_data(
                f"{owner_prefix}{result.name}: {violation.message}"
            )
            annotations.append(
                f"::{level} file={file_prop},line={line},title={title}::{message}"
            )

    return annotations


def _print_allowed(console: Console, result: RuleResult) -> None:
    for line in _allowed_lines(result):
        # markup=False: module names and reasons are printed as written.
        console.print(line, style="dim", markup=False, highlight=False)


def print_results(
    results: list[RuleResult],
    quiet: bool = False,
    *,
    codeowners: Codeowners | None = None,
) -> None:
    """Print rule results using rich colors for pass/fail states."""
    console = Console()
    # Keep file locations copyable in redirected output, even with forced colors.
    soft_wrap_locations = not getattr(console.file, "isatty", lambda: False)()
    skipped = sum(1 for result in results if result.skipped)
    warned = sum(1 for result in results if result.warned)
    timed_out = sum(1 for result in results if result.timed_out)
    passed = sum(1 for result in results if result.passed and not result.skipped)
    failed = len(results) - passed - warned - skipped - timed_out

    rendered_sections = 0
    for group_name, group_results in _group_results(results):
        visible_group_results = _filtered_group_results(group_results, quiet)
        if quiet and group_name is not None and not visible_group_results:
            continue

        if rendered_sections > 0:
            console.print("")

        section_name = "General" if group_name is None else group_name
        console.print(section_name, style="bold", markup=False)
        console.print("=" * len(section_name), style="bold", markup=False)

        for result in visible_group_results:
            if result.skipped:
                line = f"  — {result.name}"
                if result.skip_reason:
                    line += f" ({result.skip_reason})"
                console.print(line, style="dim", markup=False)
                continue
            if result.timed_out:
                console.print(
                    f"  ⏱ {_format_rule_name(result)} "
                    f"(timed out after {_format_timeout_seconds(result.timeout_seconds)})",
                    style="yellow",
                    markup=False,
                )
                continue

            if result.is_warning:
                console.print(f"  ⚠ {_format_rule_name(result)}", style="yellow", markup=False)
                if result.warned:
                    for context_line in result.violation_context:
                        console.print(f"    {context_line}", style="yellow", markup=False)
                    for violation in result.violations:
                        location = _violation_location(violation)
                        if location is not None:
                            console.print(
                                f"    - {location}",
                                style="yellow",
                                markup=False,
                                soft_wrap=soft_wrap_locations,
                            )
                            detail = _violation_detail(violation)
                            console.print(f"        {detail}", style="yellow", markup=False)
                        else:
                            console.print(f"    - {format_violation(violation)}", style="yellow", markup=False)
                        owners = _violation_owners(violation, codeowners)
                        if owners:
                            console.print(f"        owner: {', '.join(owners)}", style="yellow", markup=False)
                    if result.error is not None:
                        console.print(f"    - Rule error: {result.error}", style="yellow", markup=False)
                if not quiet:
                    _print_allowed(console, result)
                continue

            if result.passed:
                console.print(f"  ✓ {_format_rule_name(result)}", style="green", markup=False)
                if not quiet:
                    _print_allowed(console, result)
                continue

            console.print(f"  ✗ {_format_rule_name(result)}", style="red", markup=False)
            for context_line in result.violation_context:
                console.print(f"    {context_line}", style="red", markup=False)
            for violation in result.violations:
                location = _violation_location(violation)
                if location is not None:
                    console.print(
                        f"    - {location}",
                        style="red",
                        markup=False,
                        soft_wrap=soft_wrap_locations,
                    )
                    detail = _violation_detail(violation)
                    console.print(f"        {detail}", style="red", markup=False)
                else:
                    console.print(f"    - {format_violation(violation)}", style="red", markup=False)
                owners = _violation_owners(violation, codeowners)
                if owners:
                    console.print(f"        owner: {', '.join(owners)}", style="red", markup=False)
            if result.error is not None:
                console.print(f"    - Rule error: {result.error}", style="red", markup=False)
            if not quiet:
                _print_allowed(console, result)

        timeout_segment = ""
        group_timed_out = _group_timed_out(visible_group_results)
        if group_timed_out > 0:
            label = "timeout" if group_timed_out == 1 else "timeouts"
            timeout_segment = f", {group_timed_out} {label}"
        console.print(
            "[bold]"
            f"  {_group_passed(visible_group_results)} passed, "
            f"{_group_failed(visible_group_results)} failed{timeout_segment}"
            "[/bold]"
        )
        rendered_sections += 1

    timeout_summary = ""
    if timed_out > 0:
        label = "timeout" if timed_out == 1 else "timeouts"
        timeout_summary = f", {timed_out} {label}"
    summary = (
        f"Summary: {passed} passed, {failed} failed, {warned} warned, {skipped} skipped"
        f"{timeout_summary}, {len(results)} total rules."
    )
    if failed > 0:
        summary_color = "red"
    elif warned > 0 or timed_out > 0:
        summary_color = "yellow"
    else:
        summary_color = "green"
    console.print(f"[{summary_color}]{summary}[/{summary_color}]")

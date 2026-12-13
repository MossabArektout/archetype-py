"""Gather grounded review context and parse structured AI findings."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from archetype.ai.client import LLMClient
from archetype.ai.config import AIConfig
from archetype.ai.prompts import build_review_messages
from archetype.analysis.ast_utils import read_source
from archetype.analysis.git_utils import get_files_changed_from
from archetype.analysis.imports import build_import_graph
from archetype.analysis.path_filters import is_path_excluded, normalize_exclude_patterns
from archetype.config import load_check_config
from archetype.init import detect_project_structure

SEVERITY_ORDER: dict[str, int] = {"info": 0, "low": 1, "medium": 2, "high": 3}
_DEFAULT_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "env",
    "node_modules",
    "venv",
}


@dataclass
class Finding:
    """One architecture concern reported by the model."""

    severity: str
    summary: str
    rule: str | None = None
    file: str | None = None
    line: int | None = None
    suggestion: str | None = None
    question: str | None = None
    confidence: float | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "severity": self.severity,
            "rule": self.rule,
            "file": self.file,
            "line": self.line,
            "summary": self.summary,
            "suggestion": self.suggestion,
            "question": self.question,
            "confidence": self.confidence,
        }


@dataclass
class ReviewReport:
    """Parsed model output for one review."""

    summary: str = ""
    findings: list[Finding] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "summary": self.summary,
            "findings": [finding.to_dict() for finding in self.findings],
            "questions": list(self.questions),
        }


@dataclass
class ReviewContext:
    """Everything needed to build a grounded review request."""

    project_root: Path
    scope: str
    standards: str
    graph_facts: str
    code_blocks: str
    targets: list[str]
    truncated: bool = False
    discovered: int = 0


def analysis_root(project_root: Path) -> Path:
    """Return the directory static analysis should walk for a project."""
    structure = detect_project_structure(project_root.resolve())
    if structure.get("layout") == "src":
        return project_root.resolve() / "src"
    return project_root.resolve()


def _relative(path: Path, project_root: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _discover_python_files(
    project_root: Path,
    *,
    excludes: Sequence[str],
) -> list[Path]:
    root = project_root.resolve()
    normalized = normalize_exclude_patterns(excludes)
    files: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if any(part in _DEFAULT_EXCLUDED_DIRS for part in path.parts):
            continue
        if is_path_excluded(path, root, normalized):
            continue
        files.append(path)
    return files


def collect_targets(
    project_root: Path,
    *,
    files: Sequence[str] | None = None,
    changed_from: str | None = None,
    excludes: Sequence[str] = (),
    max_files: int = 20,
) -> tuple[list[Path], bool, int]:
    """Select files to review and return ``(selected, truncated, discovered)``."""
    root = project_root.resolve()
    normalized = normalize_exclude_patterns(excludes)

    if files:
        selected: list[Path] = []
        for raw in files:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = root / candidate
            candidate = candidate.resolve()
            if candidate.suffix != ".py":
                raise ValueError(f"Not a Python file: {raw}")
            if not candidate.is_file():
                raise ValueError(f"File not found: {raw}")
            selected.append(candidate)
        ordered = sorted(dict.fromkeys(selected))
        return ordered[:max_files], len(ordered) > max_files, len(ordered)

    if changed_from:
        try:
            changed = get_files_changed_from(
                changed_from,
                root,
                exclude_patterns=normalized,
            )
        except (FileNotFoundError, OSError, subprocess.CalledProcessError) as exc:
            details = getattr(exc, "stderr", "") or str(exc)
            raise ValueError(
                f"Unable to run git diff for '{changed_from}': {details.strip()}"
            ) from exc
        ordered = sorted(changed)
        return ordered[:max_files], len(ordered) > max_files, len(ordered)

    discovered = _discover_python_files(root, excludes=normalized)
    return discovered[:max_files], len(discovered) > max_files, len(discovered)


def load_standards(project_root: Path, *, max_chars: int = 12000) -> str:
    """Read the declared architecture standards for a project."""
    root = project_root.resolve()
    pieces: list[str] = []
    sources = (
        ("architecture.py", root / "architecture.py"),
        ("ARCHITECTURE.md", root / "ARCHITECTURE.md"),
        ("docs/ARCHITECTURE.md", root / "docs" / "ARCHITECTURE.md"),
    )
    for label, path in sources:
        if not path.is_file():
            continue
        try:
            text = read_source(path) if path.suffix == ".py" else path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        pieces.append(f"--- {label} ---\n{text.strip()}")
    if not pieces:
        return ""
    combined = "\n\n".join(pieces)
    if len(combined) > max_chars:
        combined = combined[:max_chars] + "\n... (standards truncated)"
    return combined


def build_graph_facts(
    project_root: Path,
    *,
    excludes: Sequence[str] = (),
    max_edges: int = 200,
) -> str:
    """Render a compact, factual summary of the internal import graph."""
    root = project_root.resolve()
    graph = build_import_graph(analysis_root(root), exclude_patterns=list(excludes))
    lines = [
        f"Modules discovered: {graph.number_of_nodes()}",
        f"Internal import edges discovered: {graph.number_of_edges()}",
    ]
    if graph.number_of_nodes() == 0:
        lines.append("(no Python modules were discovered)")
        return "\n".join(lines)

    lines.append("Edges (source -> target @ file:line):")
    rendered = 0
    for source, target, data in sorted(graph.edges(data=True)):
        if rendered >= max_edges:
            lines.append(f"... ({graph.number_of_edges() - rendered} more edges truncated)")
            break
        file_attr = data.get("file")
        line_attr = data.get("line") or 0
        location = ""
        if file_attr:
            location = f" @ {_relative(Path(str(file_attr)), root)}:{line_attr}"
        lines.append(f"  {source} -> {target}{location}")
        rendered += 1
    return "\n".join(lines)


def _scope_name(project_root: Path) -> str:
    structure = detect_project_structure(project_root.resolve())
    package = structure.get("top_level_package")
    return str(package) if package else ""


def build_code_blocks(
    paths: Sequence[Path],
    project_root: Path,
    *,
    max_total_chars: int = 16000,
) -> str:
    """Render selected files with line numbers, within a character budget."""
    if not paths:
        return ""
    root = project_root.resolve()
    per_file = max(1000, max_total_chars // max(1, len(paths)))
    blocks: list[str] = []
    used = 0

    for path in paths:
        try:
            text = read_source(path)
        except (OSError, UnicodeDecodeError) as exc:
            blocks.append(f"<file path=\"{_relative(path, root)}\" skipped=\"true\">\n{exc}\n</file>")
            continue

        header = f"<file path=\"{_relative(path, root)}\">"
        body_lines: list[str] = []
        body_size = 0
        truncated = False
        for number, line in enumerate(text.splitlines(), start=1):
            rendered = f"{number:>5} | {line}"
            if body_size + len(rendered) + 1 > per_file or used + body_size + len(rendered) > max_total_chars:
                truncated = True
                break
            body_lines.append(rendered)
            body_size += len(rendered) + 1
        used += body_size
        if truncated:
            body_lines.append("... (truncated)")
        blocks.append(header + "\n" + "\n".join(body_lines) + "\n</file>")
        if used >= max_total_chars:
            blocks.append("... (remaining files omitted due to the size limit)")
            break
    return "\n\n".join(blocks)


def build_review_context(
    project_root: Path,
    *,
    files: Sequence[str] | None = None,
    changed_from: str | None = None,
    excludes: Sequence[str] | None = None,
    max_files: int = 20,
    max_snippet_chars: int = 16000,
    include_graph: bool = True,
) -> ReviewContext:
    """Assemble standards, graph facts, and code for one review request."""
    root = project_root.resolve()
    if excludes is None:
        excludes = list(load_check_config(root).exclude_patterns or [])

    targets, truncated, discovered = collect_targets(
        root,
        files=files,
        changed_from=changed_from,
        excludes=excludes,
        max_files=max_files,
    )
    standards = load_standards(root, max_chars=max(2000, max_snippet_chars // 2))
    graph_facts = build_graph_facts(root, excludes=excludes) if include_graph else ""
    code_blocks = build_code_blocks(
        targets,
        root,
        max_total_chars=max_snippet_chars,
    )
    return ReviewContext(
        project_root=root,
        scope=_scope_name(root),
        standards=standards,
        graph_facts=graph_facts,
        code_blocks=code_blocks,
        targets=[_relative(path, root) for path in targets],
        truncated=truncated,
        discovered=discovered,
    )


def _as_str(value: object) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _as_line(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
        return number if number > 0 else None
    return None


def _as_confidence(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(0.0, min(1.0, float(value)))


def _normalize_severity(value: object) -> str:
    if not isinstance(value, str):
        return "medium"
    lowered = value.strip().lower()
    aliases = {
        "critical": "high",
        "error": "high",
        "warning": "medium",
        "warn": "medium",
        "note": "info",
    }
    lowered = aliases.get(lowered, lowered)
    return lowered if lowered in SEVERITY_ORDER else "medium"


def parse_review_payload(payload: Mapping[str, Any]) -> ReviewReport:
    """Normalize a model JSON payload into a :class:`ReviewReport`."""
    raw_findings = payload.get("findings")
    if raw_findings is None:
        raw_findings = payload.get("issues")
    if not isinstance(raw_findings, list):
        raw_findings = []

    findings: list[Finding] = []
    for raw in raw_findings:
        if not isinstance(raw, Mapping):
            continue
        summary = _as_str(raw.get("summary")) or _as_str(raw.get("message")) or _as_str(
            raw.get("description")
        )
        if not summary:
            continue
        findings.append(
            Finding(
                severity=_normalize_severity(raw.get("severity")),
                summary=summary,
                rule=_as_str(raw.get("rule")) or _as_str(raw.get("standard")),
                file=_as_str(raw.get("file")) or _as_str(raw.get("path")),
                line=_as_line(raw.get("line")),
                suggestion=_as_str(raw.get("suggestion")) or _as_str(raw.get("fix")),
                question=_as_str(raw.get("question")),
                confidence=_as_confidence(raw.get("confidence")),
            )
        )

    findings.sort(
        key=lambda finding: (
            -SEVERITY_ORDER.get(finding.severity, 0),
            finding.file or "",
            finding.line or 0,
        )
    )

    raw_questions = payload.get("questions")
    questions: list[str] = []
    if isinstance(raw_questions, list):
        for item in raw_questions:
            text = _as_str(item)
            if text:
                questions.append(text)
    for finding in findings:
        if finding.question and finding.question not in questions:
            questions.append(finding.question)

    return ReviewReport(
        summary=_as_str(payload.get("summary")) or "",
        findings=findings,
        questions=questions,
    )


def run_review(
    config: AIConfig,
    context: ReviewContext,
    *,
    client: LLMClient | None = None,
    extra_questions: Sequence[str] = (),
) -> ReviewReport:
    """Send one review request and return the parsed report."""
    messages = build_review_messages(
        project_name=context.project_root.name,
        scope=context.scope,
        standards=context.standards,
        graph_facts=context.graph_facts,
        code_blocks=context.code_blocks,
        extra_questions=extra_questions,
    )
    reviewer = client or LLMClient(config)
    payload = reviewer.complete_json(messages)
    return parse_review_payload(payload)


def should_fail(report: ReviewReport, fail_on: str) -> bool:
    """Return whether a report should fail the run at the given threshold."""
    if fail_on == "off":
        return False
    threshold = SEVERITY_ORDER.get(fail_on, SEVERITY_ORDER["high"])
    return any(
        SEVERITY_ORDER.get(finding.severity, 0) >= threshold for finding in report.findings
    )


def format_review_text(report: ReviewReport, context: ReviewContext) -> str:
    """Render a human-readable review report."""
    lines: list[str] = []
    reviewed = ", ".join(context.targets[:5]) if context.targets else "no files"
    if len(context.targets) > 5:
        reviewed += f" (+{len(context.targets) - 5} more)"
    lines.append(f"AI architecture review: {reviewed}")
    if context.truncated:
        lines.append(
            f"Note: reviewed {len(context.targets)} of {context.discovered} discovered files."
        )
    lines.append("")

    if report.summary:
        lines.append(report.summary)
        lines.append("")

    if not report.findings:
        lines.append("No architecture violations were found against the declared standards.")
    else:
        lines.append(f"Findings ({len(report.findings)}):")
        for finding in report.findings:
            location = ""
            if finding.file:
                location = finding.file
                if finding.line:
                    location += f":{finding.line}"
                location += "  "
            rule = f"[{finding.rule}] " if finding.rule else ""
            confidence = (
                f" (confidence {finding.confidence:.0%})"
                if finding.confidence is not None
                else ""
            )
            lines.append(
                f"  {finding.severity.upper():<6} {location}{rule}{finding.summary}{confidence}"
            )
            if finding.suggestion:
                lines.append(f"         fix: {finding.suggestion}")
            if finding.question:
                lines.append(f"         ask: {finding.question}")

    if report.questions:
        lines.append("")
        lines.append("Questions the author must answer:")
        for question in report.questions:
            lines.append(f"  - {question}")

    return "\n".join(lines)

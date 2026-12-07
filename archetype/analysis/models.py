"""Data models representing modules, imports, and analysis results."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Violation:
    """Represents a single architectural rule violation."""

    module: str
    file: Path
    line: int
    message: str
    # Files of every import edge involved in the violation (e.g. each hop of a
    # transitive path or cycle). Used by --changed-from scoping so a violation
    # is kept when any hop's file changed, not only the anchor file.
    edge_files: tuple[Path, ...] = ()


@dataclass
class RuleResult:
    """Represents the execution outcome for a single architecture rule."""

    name: str
    passed: bool
    violations: list[Violation] = field(default_factory=list)
    error: Exception | None = None
    warned: bool = False
    is_warning: bool = False
    skipped: bool = False
    skip_reason: str | None = None
    group: str | None = None
    since_date: str | None = None
    escalate_date: str | None = None
    policy: str = "error"
    timed_out: bool = False
    timeout_seconds: float | None = None
    filtered_violations: list[Violation] = field(default_factory=list)
    suppressed_violations: list[Violation] = field(default_factory=list)
    violation_context: list[str] = field(default_factory=list)

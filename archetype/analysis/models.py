"""Data models representing modules, imports, and analysis results."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn


@dataclass(frozen=True)
class ImportSite:
    """One import statement behind an edge of the import graph.

    ``kind`` is ``"runtime"`` for an import that runs when its module is
    imported, ``"lazy"`` for one inside a function body, and
    ``"type_checking"`` for one under ``if TYPE_CHECKING:``.
    """

    file: Path
    line: int
    kind: str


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
    # The imported module this violation is about, for violations about one
    # import. Text reports show it as "imports <target>"; JSON and SARIF
    # include it. Leave it as None for violations about a whole module (a
    # naming rule, a size limit): reports then show the message instead.
    target: str | None = None
    # What identifies the finding in a baseline, for a finding whose module,
    # location and message can change while it stays the same finding. A
    # group of modules that import each other, for example, is the same
    # group while the cycle shown for it changes. When set, a baseline
    # matches the violation by rule and fingerprint alone.
    fingerprint: str | None = None
    # How the import at ``file`` and ``line`` runs: "runtime", "lazy" (inside
    # a function) or "type_checking", as in ``ImportSite.kind``. For a chain
    # or a cycle, that is its first import. Filled in from the import graph
    # when a rule leaves it out; None when there is no import at that line.
    # Baselines ignore it, so moving an import into a function is not new.
    import_kind: str | None = None


@dataclass(frozen=True)
class AllowedImport:
    """An import a rule would report, but that an ``Allow`` exception permits.

    Reports list these as suppressed, with the exception's reason, so an
    allowed import stays visible instead of disappearing from the output.
    """

    module: str
    target: str
    file: Path
    line: int
    reason: str


class ArchitectureViolation(AssertionError):
    """Raised by a rule to report one or more violations.

    Built-in rules raise this, and custom checks can too (most easily
    through :func:`fail`). It subclasses ``AssertionError``, so plain
    ``assert`` statements and code that catches ``AssertionError`` keep
    working.
    """

    def __init__(
        self,
        message: str,
        violations: Iterable[Violation] = (),
        *,
        context: Iterable[str] = (),
    ) -> None:
        super().__init__(message)
        self.violations: list[Violation] = list(violations)
        self.violation_context: list[str] = list(context)


def fail(
    violations: Iterable[Violation],
    message: str | None = None,
    *,
    context: Iterable[str] = (),
) -> NoReturn:
    """Report violations from a rule and stop it.

    ``message`` summarizes the failure; ``context`` lines are shown above
    the violations in reports (for example, what the rule allows).
    """
    collected = list(violations)
    if message is None:
        message = f"{len(collected)} violation(s) found."
    raise ArchitectureViolation(message, collected, context=context)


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
    # Imports the rule would have reported, permitted by an ``Allow`` exception.
    allowed_imports: list[AllowedImport] = field(default_factory=list)
    # What the rule raised to fail, kept so pytest can show a plain ``assert``.
    assertion: AssertionError | None = field(default=None, repr=False, compare=False)

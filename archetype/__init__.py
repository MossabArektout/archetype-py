"""Archetype public package exports."""

from __future__ import annotations

import importlib
import warnings

from archetype.analysis.allow import Allow
from archetype.analysis.coverage import IncompleteAnalysisError
from archetype.analysis.imports import ImportGraphBuildError
from archetype.analysis.models import (
    AllowedImport,
    ArchitectureViolation,
    RuleResult,
    Violation,
    fail,
)
from archetype.api import Report, run
from archetype.dsl.query import current_project, imports
from archetype.project import Project, using_project
from archetype.rule import escalate, group, rule, since, skip, use, warn
from archetype.rules import module

__all__ = [
    # Writing rules
    "rule",
    "group",
    "warn",
    "skip",
    "since",
    "escalate",
    "use",
    "imports",
    "module",
    "Allow",
    # Custom checks
    "current_project",
    "fail",
    "Violation",
    "ArchitectureViolation",
    # Running checks from Python
    "run",
    "Report",
    "RuleResult",
    "AllowedImport",
    "Project",
    "using_project",
    # Errors
    "IncompleteAnalysisError",
    "ImportGraphBuildError",
]

# Names that were public before 1.0 and still import, with a warning, until
# they are removed. Each maps to (module, attribute, what to use instead).
_DEPRECATED = {
    "load_project": (
        "archetype.dsl.query",
        "load_project",
        "Use archetype.run() to check a project, or archetype.Project.load() "
        "with archetype.using_project() to load one.",
    ),
    "registry": (
        "archetype.rule",
        "registry",
        "It is internal. Use archetype.run() to run a project's rules.",
    ),
}


def __getattr__(name: str) -> object:
    if name in _DEPRECATED:
        module_name, attribute, instead = _DEPRECATED[name]
        warnings.warn(
            f"archetype.{name} is deprecated and will be removed in a future release. {instead}",
            DeprecationWarning,
            stacklevel=2,
        )
        return getattr(importlib.import_module(module_name), attribute)
    raise AttributeError(f"module 'archetype' has no attribute {name!r}")

"""Archetype public package exports."""

from archetype.analysis.allow import Allow
from archetype.analysis.models import (
    AllowedImport,
    ArchitectureViolation,
    RuleResult,
    Violation,
    fail,
)
from archetype.api import Report, run
from archetype.dsl.query import current_project, imports, load_project
from archetype.project import Project, using_project
from archetype.rule import escalate, group, registry, rule, since, skip, use, warn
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
    "registry",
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
    "load_project",
]

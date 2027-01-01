"""Pytest plugin hooks for auto-discovering and executing architecture rules."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from archetype.analysis.coverage import (
    format_duplicate_modules,
    format_unanalyzed_packages,
    require_modules,
    require_scope_coverage,
)
from archetype.analysis.imports import ImportGraphBuildError, unanalyzed_packages
from archetype.analysis.models import ArchitectureViolation, RuleResult
from archetype.api import is_blocking, load_rules_file
from archetype.config import load_check_config, resolve_packages, unknown_rule_policies
from archetype.init import detect_src_root
from archetype.project import Project, using_project
from archetype.reporter import format_violation
from archetype.rule import RuleRegistry, using_registry


def _is_archetype_module_name(name: str) -> bool:
    return name == "archetype" or name.startswith("archetype.")


def _imports_archetype(file_path: Path) -> bool:
    """Return whether a file imports archetype, read from its source without running it.

    The plugin is active in every pytest run where archetype is installed,
    and pytest offers it every file it walks past. A file that does not
    import archetype cannot define rules, so it is left alone: it is not
    executed, and no import graph or cache is built for its folder.
    """
    try:
        source = file_path.read_bytes()
    except OSError:
        return False
    try:
        tree = ast.parse(source, filename=str(file_path))
    except (SyntaxError, ValueError):
        # Collect a broken rules file so its error is reported; leave a
        # broken unrelated file to whatever else reads it.
        return b"archetype" in source
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(_is_archetype_module_name(alias.name) for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if not node.level and node.module and _is_archetype_module_name(node.module):
                return True
    return False


def pytest_collect_file(file_path: Path, parent: pytest.Collector):  # type: ignore[override]
    """Collect architecture.py files that import archetype as Archetype rule containers."""
    if file_path.name == "architecture.py" and _imports_archetype(file_path):
        return ArchetypeFile.from_parent(parent, path=file_path)
    return None


class ArchetypeFile(pytest.File):
    """Custom collector for architecture.py files."""

    def collect(self):
        # Each architecture.py gets its own registry and project, so in a
        # monorepo every file's rules run against the project they belong to,
        # not whichever project was collected last.
        project_root = self.path.parent
        config = load_check_config(project_root)
        rule_policies = config.rule_policies or {}
        # Load the project with the same settings as `archetype check`, so
        # excluded paths are left out here too.
        packages = resolve_packages(project_root, config.packages or [])
        project = Project.load(
            project_root,
            src_root=detect_src_root(project_root),
            use_cache=True if config.cache is None else config.cache,
            exclude=list(config.exclude_patterns or []),
            include_type_checking=bool(config.include_type_checking_imports),
            packages=packages,
        )
        rule_registry = RuleRegistry()

        with using_registry(rule_registry), using_project(project):
            load_rules_file(self.path, project_root)

        # Only a file that registered rules is an archetype rules file (an
        # unrelated architecture.py, such as a model definition, is left
        # alone). Its rules must not pass on imports the graph cannot see.
        if rule_registry.rules:
            # Output printed while collecting is hidden; a pytest warning
            # shows in the run's warnings summary.
            for message in unknown_rule_policies(
                config,
                (getattr(func, "_rule_name", func.__name__) for func in rule_registry.rules),
            ):
                self.warn(pytest.PytestWarning(f"archetype: {message}"))
            try:
                require_modules(project.graph, project_root, packages)
                coverage = require_scope_coverage(project.graph, project_root)
            except ImportGraphBuildError as exc:
                raise self.CollectError(f"archetype: {exc}") from exc
            if coverage.duplicates:
                message = "\n".join(format_duplicate_modules(coverage.duplicates, project_root))
                self.warn(pytest.PytestWarning(f"archetype: {message}"))
            unanalyzed = unanalyzed_packages(
                project_root, exclude_patterns=config.exclude_patterns, packages=packages
            )
            if unanalyzed:
                self.warn(
                    pytest.PytestWarning(f"archetype: {format_unanalyzed_packages(unanalyzed)}")
                )

        for rule_func in rule_registry.rules:
            rule_name = getattr(rule_func, "_rule_name", rule_func.__name__)
            group_name = getattr(rule_func, "_group", None)
            item_name = (
                f"{group_name}::{rule_name}" if group_name is not None else rule_name
            )
            yield ArchetypeItem.from_parent(
                self,
                name=item_name,
                rule_func=rule_func,
                rule_registry=rule_registry,
                file_path=self.path,
                policy=rule_policies.get(rule_name, "error"),
                project=project,
            )


class ArchetypeItem(pytest.Item):
    """Custom pytest test item wrapping a single architecture rule callable."""

    def __init__(
        self,
        *,
        name: str,
        parent: pytest.Collector,
        rule_func,
        rule_registry: RuleRegistry,
        file_path: Path,
        policy: str,
        project: Project | None = None,
    ) -> None:
        super().__init__(name=name, parent=parent)
        self.rule_func = rule_func
        self.rule_registry = rule_registry
        self.file_path = file_path
        self.policy = policy
        self.project = project

    def runtest(self) -> None:
        if self.policy == "off":
            pytest.skip("Rule disabled by policy")

        if getattr(self.rule_func, "_skipped", False):
            reason = getattr(self.rule_func, "_skip_reason", None) or "Rule temporarily skipped"
            pytest.skip(reason)

        # Run the rule through the registry, like `archetype check` and
        # `archetype.run()`, so a rule cannot pass here and fail there.
        rule_name = getattr(self.rule_func, "_rule_name", self.rule_func.__name__)
        (result,) = self.rule_registry.run_all(
            rule_filter=(rule_name,),
            rule_policies={rule_name: self.policy},
            project=self.project,
        )
        self._report(result)

    def _report(self, result: RuleResult) -> None:
        """Turn a rule's result into the matching pytest outcome."""
        if result.skipped:
            pytest.skip(result.skip_reason or "Rule temporarily skipped")

        if result.timed_out:
            timeout = result.timeout_seconds
            display = "<unknown>" if timeout is None else f"{float(timeout):g}"
            pytest.fail(f"Rule timed out after {display} seconds.", pytrace=False)

        if result.warned:
            reason = self._warning_reason(result)
            self.add_marker(pytest.mark.xfail(reason=reason, strict=False))
            pytest.xfail(reason)

        if not is_blocking(result):
            return
        if result.error is not None:
            raise result.error
        # The original exception keeps its traceback and message. A rule that
        # returned a failed RuleResult raised nothing.
        failure = result.assertion or ArchitectureViolation(f"Rule '{self.name}' failed.")
        setattr(failure, "violations", result.violations)
        setattr(failure, "violation_context", result.violation_context)
        raise failure

    @staticmethod
    def _warning_reason(result: RuleResult) -> str:
        if result.error is not None:
            return f"Warning-only rule error: {result.error}"
        if result.violations:
            details = "; ".join(format_violation(violation) for violation in result.violations)
        else:
            details = str(result.assertion or "")
            if not details and result.violation_context:
                return "; ".join(result.violation_context)
        return f"Warning-only rule violation{f': {details}' if details else ''}"

    def repr_failure(self, excinfo, style=None):  # type: ignore[override]
        err = excinfo.value
        if isinstance(err, AssertionError):
            violations = getattr(err, "violations", None)
            if violations:
                lines = [f"Rule '{self.name}' violations:"]
                for context_line in getattr(err, "violation_context", []):
                    lines.append(f"  {context_line}")
                lines.extend(f"  - {format_violation(violation)}" for violation in violations)
                return "\n".join(lines)
        return super().repr_failure(excinfo, style=style)

    def reportinfo(self):
        return self.file_path, None, self.name

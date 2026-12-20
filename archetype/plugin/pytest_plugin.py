"""Pytest plugin hooks for auto-discovering and executing architecture rules."""

from __future__ import annotations

import ast
import importlib.util
import uuid
from pathlib import Path

import pytest

from archetype.analysis.allow import clear_allowed_imports
from archetype.analysis.coverage import IncompleteAnalysisError, require_scope_coverage
from archetype.analysis.models import RuleResult
from archetype.config import load_check_config, resolve_packages, unknown_rule_policies
from archetype.dsl.query import clear_pattern_diagnostics, get_pattern_diagnostics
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
        project = Project.load(
            project_root,
            use_cache=True if config.cache is None else config.cache,
            exclude=list(config.exclude_patterns or []),
            include_type_checking=bool(config.include_type_checking_imports),
            packages=resolve_packages(project_root, config.packages or []),
        )
        rule_registry = RuleRegistry()

        module_name = f"_archetype_pytest_architecture_{uuid.uuid4().hex}"
        spec = importlib.util.spec_from_file_location(module_name, self.path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Could not load architecture module at {self.path}")

        module = importlib.util.module_from_spec(spec)
        with using_registry(rule_registry), using_project(project):
            spec.loader.exec_module(module)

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
                require_scope_coverage(project.graph, project_root)
            except IncompleteAnalysisError as exc:
                raise self.CollectError(f"archetype: {exc}") from exc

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
        file_path: Path,
        policy: str,
        project: Project | None = None,
    ) -> None:
        super().__init__(name=name, parent=parent)
        self.rule_func = rule_func
        self.file_path = file_path
        self.policy = policy
        self.project = project

    def runtest(self) -> None:
        if self.policy == "off":
            pytest.skip("Rule disabled by policy")

        if getattr(self.rule_func, "_skipped", False):
            reason = getattr(self.rule_func, "_skip_reason", None) or "Rule temporarily skipped"
            pytest.skip(reason)

        # The CLI/registry turn a pattern that matched no modules into a
        # warning; this item calls the rule directly, so collect the same
        # diagnostics here instead of letting the rule pass silently.
        clear_pattern_diagnostics()
        # Allowed imports are only shown in archetype check reports; clear
        # them so they do not pile up across items in this thread.
        clear_allowed_imports()
        try:
            if self.project is not None:
                with using_project(self.project):
                    outcome = self.rule_func()
            else:
                outcome = self.rule_func()
        except AssertionError as exc:
            diagnostics = get_pattern_diagnostics()
            if diagnostics:
                setattr(
                    exc,
                    "violation_context",
                    [*diagnostics, *getattr(exc, "violation_context", [])],
                )
            if self.policy == "warning":
                violations = getattr(exc, "violations", [])
                details = "; ".join(format_violation(violation) for violation in violations)
                reason = "Warning-only rule violation"
                if details:
                    reason += f": {details}"
                self.add_marker(pytest.mark.xfail(reason=reason, strict=False))
                pytest.xfail(reason)
            raise
        except Exception as exc:
            diagnostics = get_pattern_diagnostics()
            if diagnostics:
                setattr(
                    exc,
                    "violation_context",
                    [*diagnostics, *getattr(exc, "violation_context", [])],
                )
            if self.policy == "warning":
                reason = f"Warning-only rule error: {exc}"
                self.add_marker(pytest.mark.xfail(reason=reason, strict=False))
                pytest.xfail(reason)
            raise

        diagnostics = get_pattern_diagnostics()
        if not isinstance(outcome, RuleResult):
            if diagnostics:
                reason = "; ".join(diagnostics)
                self.add_marker(pytest.mark.xfail(reason=reason, strict=False))
                pytest.xfail(reason)
            return

        if diagnostics and not outcome.skipped and not outcome.timed_out:
            outcome.violation_context = [*diagnostics, *outcome.violation_context]
            if outcome.passed and not outcome.warned:
                outcome.passed = False
                outcome.warned = True
                outcome.is_warning = True

        if outcome.skipped:
            pytest.skip(outcome.skip_reason or "Rule temporarily skipped")

        if outcome.timed_out:
            timeout_seconds = outcome.timeout_seconds
            if timeout_seconds is None:
                timeout_display = "<unknown>"
            else:
                timeout_display = f"{float(timeout_seconds):g}"
            pytest.fail(
                f"Rule timed out after {timeout_display} seconds.",
                pytrace=False,
            )

        if outcome.warned:
            details = "; ".join(
                format_violation(violation) for violation in outcome.violations
            )
            if not details:
                details = "; ".join(outcome.violation_context)
            reason = f"Warning-only rule violation: {details}" if details else "Warning-only rule"
            self.add_marker(pytest.mark.xfail(reason=reason, strict=False))
            pytest.xfail(reason)

        if self.policy == "warning" and not outcome.passed:
            details = "; ".join(
                format_violation(violation) for violation in outcome.violations
            )
            reason = "Warning-only rule violation"
            if details:
                reason += f": {details}"
            elif outcome.error is not None:
                reason = f"Warning-only rule error: {outcome.error}"
            self.add_marker(pytest.mark.xfail(reason=reason, strict=False))
            pytest.xfail(reason)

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

"""Run architecture checks from Python code and get the results back.

    import archetype

    report = archetype.run(".")
    if not report.passed:
        for result in report.failures:
            print(result.name, len(result.violations))

``run()`` builds its own :class:`~archetype.project.Project` and its own rule
registry for every call, so it never touches process-wide state: two
projects can be checked in the same program, one after the other or from
different threads.
"""

from __future__ import annotations

import importlib.util
import sys
import threading
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar, cast

from archetype.analysis.coverage import (
    format_duplicate_modules,
    format_unanalyzed_packages,
    require_modules,
    require_scope_coverage,
)
from archetype.analysis.imports import unanalyzed_packages
from archetype.analysis.models import RuleResult, Violation
from archetype.config import (
    load_check_config,
    resolve_packages,
    warn_unknown_rule_policies,
)
from archetype.init import detect_src_root
from archetype.project import Project, using_project
from archetype.reporter import format_results_json
from archetype.rule import RuleRegistry, use, using_registry

_SettingT = TypeVar("_SettingT")


def is_blocking(result: RuleResult) -> bool:
    """Return whether a rule result fails a run (the CLI exits 1 on these)."""
    return (not result.passed and not result.warned) or result.timed_out


@dataclass
class Report:
    """The outcome of :func:`run`: one :class:`RuleResult` per rule."""

    project: Project
    results: list[RuleResult]

    @property
    def passed(self) -> bool:
        """True when no rule failed. Warnings and skipped rules do not fail a run."""
        return not self.failures

    @property
    def failures(self) -> list[RuleResult]:
        """Rules that failed: violations, errors or timeouts that are not warnings."""
        return [result for result in self.results if is_blocking(result)]

    @property
    def warnings(self) -> list[RuleResult]:
        """Rules that found violations but are configured as warnings."""
        return [result for result in self.results if result.warned]

    @property
    def violations(self) -> list[Violation]:
        """Every violation reported by a failing or warning rule."""
        return [
            violation
            for result in self.results
            if not result.skipped
            for violation in result.violations
        ]

    def __iter__(self) -> Iterator[RuleResult]:
        return iter(self.results)

    def __len__(self) -> int:
        return len(self.results)

    def to_dict(self) -> Mapping[str, object]:
        """Return the same JSON-serializable payload as ``archetype check --format json``."""
        return format_results_json(self.results, project_root=self.project.project_root)


# sys.path is process-wide: serialize the temporary insertion so concurrent
# run() calls cannot remove each other's entry while a rules file imports.
_SYS_PATH_LOCK = threading.Lock()

# Modules imported by rules files, with the project each came from. In a
# monorepo two projects can each have an ``arch_helpers.py``; Python would
# hand the second project the first one's copy.
_RULES_FILE_IMPORTS: dict[str, Path] = {}


def _forget_other_projects_modules(project_root: Path) -> None:
    """Drop cached modules of other projects that ``project_root`` has its own copy of."""
    for name, owner in list(_RULES_FILE_IMPORTS.items()):
        top_level = project_root / name.split(".", 1)[0]
        if owner != project_root and (
            top_level.is_dir() or top_level.with_suffix(".py").is_file()
        ):
            sys.modules.pop(name, None)
            del _RULES_FILE_IMPORTS[name]


def load_rules_file(rules_file: Path, project_root: Path) -> None:
    """Execute a rules file so its ``@rule`` functions register into the active registry.

    ``project_root`` is importable while the file runs, so it can import
    modules that sit beside it.
    """
    module_name = f"_archetype_api_architecture_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, rules_file)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load architecture module from: {rules_file}")
    module = importlib.util.module_from_spec(spec)
    with _SYS_PATH_LOCK:
        original_sys_path = list(sys.path)
        _forget_other_projects_modules(project_root)
        already_imported = set(sys.modules)
        try:
            sys.path.insert(0, str(project_root))
            spec.loader.exec_module(module)
        finally:
            sys.path[:] = original_sys_path
            for name in set(sys.modules) - already_imported:
                file = getattr(sys.modules[name], "__file__", None)
                if file and Path(file).is_relative_to(project_root):
                    _RULES_FILE_IMPORTS[name] = project_root


def run(
    path: str | Path = ".",
    *,
    rules: object | None = None,
    group: str | None = None,
    exclude: list[str] | tuple[str, ...] | None = None,
    use_cache: bool | None = None,
    workers: int | None = None,
    policies: Mapping[str, str] | None = None,
    include_type_checking: bool | None = None,
    config: bool = True,
) -> Report:
    """Check the project at ``path`` and return a :class:`Report`.

    Args:
        path: The project's root directory.
        rules: Which rules to run. By default, the ``architecture.py`` file in
            ``path``. Can also be the path to another rules file, a module of
            ``@rule`` functions, a single rule function, or a list of them.
        group: Only run rules defined inside ``with group(name):``.
        exclude: Path patterns to leave out of the import graph.
        use_cache: Reuse the cached import graph when files have not changed.
        workers: Number of threads to run rules on.
        policies: Per-rule policy overrides, ``{"rule name": "error" | "warning" | "off"}``.
        include_type_checking: Check imports under ``if TYPE_CHECKING:`` too.
            By default they are left out, since they never run.
        config: Read defaults from ``archetype.toml`` or ``[tool.archetype]`` in
            ``pyproject.toml``, the same way ``archetype check`` does. Arguments
            passed here take precedence over the file.

    Raises:
        FileNotFoundError: No ``architecture.py`` (or given rules file) exists.
        ValueError: The project's Archetype configuration is invalid, no Python
            modules were found, no rules are defined, or no rule is in ``group``.
        archetype.ImportGraphBuildError: A Python file in the project cannot
            be read or parsed (a ``ValueError``). The message names the file.
        archetype.IncompleteAnalysisError: At least as many
            of the project's own imports failed to resolve as resolved, because
            the code imports its modules from another folder than ``path``
            (a ``ValueError``). Rules would pass without seeing those imports;
            the message names the folder to run from instead.

    Errors raised *inside* a rule do not propagate: they are recorded on that
    rule's result (``result.error``) and count as a failure, as in the CLI.
    """
    project_root = Path(path).resolve()
    settings = load_check_config(project_root) if config else None

    def setting(value: _SettingT | None, name: str) -> _SettingT | None:
        if value is not None or settings is None:
            return value
        return cast(_SettingT | None, getattr(settings, name))

    effective_exclude = setting(exclude, "exclude_patterns")
    effective_cache = setting(use_cache, "cache")
    effective_workers = setting(workers, "workers")
    effective_group = setting(group, "group_filter")
    effective_type_checking = setting(include_type_checking, "include_type_checking_imports")
    effective_policies = dict((settings.rule_policies or {}) if settings is not None else {})
    effective_policies.update(policies or {})

    rules_file: Path | None = None
    if rules is None:
        rules_file = project_root / "architecture.py"
    elif isinstance(rules, (str, Path)):
        rules_file = Path(rules).resolve()
    if rules_file is not None and not rules_file.is_file():
        raise FileNotFoundError(f"architecture.py not found. Looked for: {rules_file}")

    packages = resolve_packages(
        project_root, (settings.packages or []) if settings is not None else []
    )
    project = Project.load(
        project_root,
        src_root=detect_src_root(project_root),
        use_cache=True if effective_cache is None else effective_cache,
        exclude=list(effective_exclude or []),
        include_type_checking=bool(effective_type_checking),
        packages=packages,
    )
    require_modules(project.graph, project_root, packages)
    coverage = require_scope_coverage(project.graph, project_root)
    if coverage.duplicates:
        message = "\n".join(format_duplicate_modules(coverage.duplicates, project_root))
        print(f"Warning: {message}", file=sys.stderr)
    unanalyzed = unanalyzed_packages(
        project_root, exclude_patterns=effective_exclude, packages=packages
    )
    if unanalyzed:
        print(f"Warning: {format_unanalyzed_packages(unanalyzed)}", file=sys.stderr)

    rule_registry = RuleRegistry()
    with using_registry(rule_registry), using_project(project):
        if rules_file is not None:
            load_rules_file(rules_file, project_root)
        else:
            use(rules)
        if settings is not None:
            warn_unknown_rule_policies(
                settings,
                (getattr(func, "_rule_name", func.__name__) for func in rule_registry.rules),
            )
        # A run that checks nothing must not look like a pass.
        if not rule_registry.rules:
            raise ValueError(f"{rules_file or 'rules'} defines no rules.")
        if effective_group is not None and effective_group not in rule_registry.groups:
            available = ", ".join(rule_registry.groups) or "none"
            raise ValueError(
                f"No rules in group '{effective_group}'. Available groups: {available}."
            )
        results = rule_registry.run_all(
            group_filter=effective_group,
            workers=effective_workers or 1,
            rule_policies=effective_policies,
        )
    return Report(project=project, results=results)

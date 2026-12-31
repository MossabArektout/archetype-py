"""Rule decorator and rule registration primitives for architecture checks."""

from __future__ import annotations

import contextvars
import inspect
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from functools import wraps
from pathlib import Path
from types import ModuleType

from archetype.analysis.allow import clear_allowed_imports, get_allowed_imports
from archetype.analysis.deadline import RuleTimeout, set_deadline
from archetype.analysis.git_utils import get_files_modified_after, parse_date_string
from archetype.analysis.imports import import_kinds_by_location
from archetype.analysis.models import (
    AllowedImport,
    ArchitectureViolation,
    RuleResult,
    Violation,
    fail,
)
from archetype.dsl import query as query_module
from archetype.project import Project, get_current_project, using_project

RuleFn = Callable[[], None | RuleResult | list[Violation]]
RuleEntry = tuple[RuleFn, str | None]
_current_group = threading.local()
RulePolicy = str


def _get_current_group() -> str | None:
    return getattr(_current_group, "name", None)


class _RuleGroupContext:
    def __init__(self, name: str) -> None:
        self._name = name

    def __enter__(self) -> _RuleGroupContext:
        if _get_current_group() is not None:
            raise ValueError("Rule groups cannot be nested.")
        setattr(_current_group, "name", self._name)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        setattr(_current_group, "name", None)
        return False


def _invoke(func: RuleFn) -> None | RuleResult:
    """Call a rule and normalize what it returns.

    A rule reports problems in one of two equivalent ways: by returning a
    list (or tuple) of :class:`Violation` objects, or by raising
    :class:`ArchitectureViolation` (which is what :func:`fail` and the
    built-in rules do). A returned non-empty violation list is turned into
    the raised form here, so ``@warn``, ``@since`` and ``@escalate`` treat
    both the same way. An empty list means the rule passed.

    Any other return value is an error. Ignoring it would report a rule as
    passing when it never ran (``yield``, ``async def``) or when it tried to
    report a problem (``return False``, a list of strings).
    """
    outcome = func()
    if outcome is None or isinstance(outcome, RuleResult):
        return outcome
    if isinstance(outcome, (list, tuple)) and all(
        isinstance(item, Violation) for item in outcome
    ):
        if outcome:
            fail(list(outcome))
        return None
    if inspect.iscoroutine(outcome):
        outcome.close()  # Not awaited on purpose: avoid a RuntimeWarning.
        raise TypeError(
            "Rules can't be async: the rule returned a coroutine and never ran. "
            "Define it with 'def' instead of 'async def'."
        )
    if inspect.isgenerator(outcome) or inspect.isasyncgen(outcome):
        raise TypeError(
            "Rules can't use 'yield': the rule returned a generator and never ran. "
            "Collect the violations in a list and return it."
        )
    if isinstance(outcome, (list, tuple)):
        unexpected = next(item for item in outcome if not isinstance(item, Violation))
        got = f"a {type(outcome).__name__} containing {type(unexpected).__name__}"
    else:
        got = repr(outcome) if isinstance(outcome, bool) else type(outcome).__name__
    raise TypeError(
        f"The rule returned {got}. A rule must return a list of Violation objects, "
        "or nothing when it passes."
    )


def _fill_import_kinds(results: list[RuleResult]) -> list[RuleResult]:
    """Set ``import_kind`` on violations about an import, from the active project's graph.

    Done here, once for every rule, so custom checks get it too without
    having to look it up. A kind the rule set itself is kept.
    """
    project = get_current_project()
    if project is None or project.graph is None:
        return results
    root = project.project_root or project.root or Path()
    kinds_by_module: dict[str, dict[tuple[Path, int], str]] = {}

    def filled(violation: Violation) -> Violation:
        if violation.target is None or violation.import_kind is not None:
            return violation
        module = violation.module
        if module not in kinds_by_module:
            kinds_by_module[module] = import_kinds_by_location(project.graph, module)
        # Joining keeps an absolute path as it is.
        kind = kinds_by_module[module].get((root / violation.file, violation.line))
        return violation if kind is None else replace(violation, import_kind=kind)

    for result in results:
        result.violations = [filled(violation) for violation in result.violations]
    return results


def group(name: str) -> _RuleGroupContext:
    """Context manager that assigns a group name to rules defined inside it."""
    return _RuleGroupContext(name)


class RuleRegistry:
    """In-memory registry for architecture rule callables."""

    def __init__(self) -> None:
        self._rules: list[RuleFn] = []
        self._entries: list[RuleEntry] = []
        self._by_name: dict[str, RuleFn] = {}

    def register(self, func: RuleFn) -> None:
        """Register a rule function.

        Registering the same function object under a name that is already
        registered is a no-op. This happens naturally when a shared rule
        module's already-decorated functions are re-registered through
        :func:`use` — for example when a monorepo's pytest plugin collects
        several ``architecture.py`` files that each depend on the same
        shared rule package, or when ``use`` runs right after the first
        import already triggered the decorator's own registration.

        Registering two *different* functions under the same name raises,
        since two rules silently sharing one name would be indistinguishable
        in reports.
        """
        rule_name = getattr(func, "_rule_name", func.__name__)
        existing = self._by_name.get(rule_name)
        if existing is not None:
            if existing is func:
                return
            raise ValueError(
                f"Rule name {rule_name!r} is already registered by a "
                "different function. Rule names must be unique within a "
                "project, including rules pulled in from shared rule "
                "packages via archetype.rule.use() — rename one of the "
                "conflicting rules."
            )
        group_name = getattr(func, "_group", None)
        self._rules.append(func)
        self._entries.append((func, group_name))
        self._by_name[rule_name] = func

    def clear(self) -> None:
        """Remove all registered rule functions."""
        self._rules.clear()
        self._entries.clear()
        self._by_name.clear()

    def _apply_policy(self, result: RuleResult, policy: RulePolicy) -> RuleResult:
        result.policy = policy
        if (
            policy == "warning"
            and not result.skipped
            and not result.passed
            and not result.timed_out
        ):
            result.warned = True
            result.is_warning = True
        return result

    def _run_entry(
        self,
        func: RuleFn,
        group_name: str | None,
        policy: RulePolicy = "error",
    ) -> RuleResult:
        rule_name = getattr(func, "_rule_name", func.__name__)
        since_date = getattr(func, "_since_date", None)
        if policy == "off":
            return RuleResult(
                name=rule_name,
                passed=True,
                skipped=True,
                skip_reason="Disabled by policy",
                group=group_name,
                since_date=since_date,
                policy=policy,
            )
        if getattr(func, "_skipped", False):
            return RuleResult(
                name=rule_name,
                passed=True,
                skipped=True,
                skip_reason=getattr(func, "_skip_reason", None),
                group=group_name,
                since_date=since_date,
                policy=policy,
            )
        query_module.clear_pattern_diagnostics()
        clear_allowed_imports()

        def with_pattern_diagnostics(result: RuleResult) -> RuleResult:
            if not result.allowed_imports:
                result.allowed_imports = collected_allowed_imports()
            diagnostics = collected_pattern_diagnostics()
            if not diagnostics:
                return result
            result.violation_context = [*diagnostics, *result.violation_context]
            if result.passed and not result.warned:
                result.passed = False
                result.warned = True
                result.is_warning = True
            return result

        timeout = getattr(func, "_timeout", None)
        captured_diagnostics: list[str] | None = None
        captured_allowed: list[AllowedImport] | None = None

        def collected_pattern_diagnostics() -> list[str]:
            if captured_diagnostics is not None:
                return captured_diagnostics
            return query_module.get_pattern_diagnostics()

        def collected_allowed_imports() -> list[AllowedImport]:
            if captured_allowed is not None:
                return list(captured_allowed)
            return get_allowed_imports()

        def run_func() -> None | RuleResult:
            nonlocal captured_diagnostics, captured_allowed
            if timeout is None:
                return _invoke(func)

            outcome: None | RuleResult = None
            caught_error: BaseException | None = None

            timeout_seconds = float(timeout)

            def run_rule() -> None:
                nonlocal outcome, caught_error, captured_diagnostics, captured_allowed
                query_module.clear_pattern_diagnostics()
                clear_allowed_imports()
                # Graph traversals check this deadline and raise RuleTimeout,
                # so the thread stops soon after the rule is reported as
                # timed out instead of running on in the background.
                set_deadline(timeout_seconds)
                try:
                    outcome = _invoke(func)
                except BaseException as exc:  # noqa: BLE001
                    caught_error = exc
                finally:
                    captured_diagnostics = query_module.get_pattern_diagnostics()
                    captured_allowed = get_allowed_imports()

            # A new thread starts with an empty context; copy ours so the rule
            # sees the same active project. The deadline set inside the copy
            # never leaks back into this thread.
            thread = threading.Thread(
                target=contextvars.copy_context().run,
                args=(run_rule,),
                daemon=True,
            )
            thread.start()
            thread.join(timeout_seconds)
            if thread.is_alive() or isinstance(caught_error, RuleTimeout):
                return RuleResult(
                    name=rule_name,
                    passed=False,
                    timed_out=True,
                    timeout_seconds=timeout_seconds,
                    group=group_name,
                    since_date=since_date,
                    policy=policy,
                )
            if caught_error is not None:
                raise caught_error
            if isinstance(outcome, RuleResult) and outcome.timeout_seconds is None:
                outcome.timeout_seconds = timeout_seconds
            return outcome

        try:
            outcome = run_func()
            if isinstance(outcome, RuleResult):
                outcome.name = rule_name
                if outcome.group is None:
                    outcome.group = group_name
                if outcome.since_date is None:
                    outcome.since_date = since_date
                return self._apply_policy(with_pattern_diagnostics(outcome), policy)
            return self._apply_policy(
                with_pattern_diagnostics(
                    RuleResult(
                        name=rule_name,
                        passed=True,
                        group=group_name,
                        since_date=since_date,
                        policy=policy,
                    )
                ),
                policy,
            )
        except AssertionError as exc:
            violations = getattr(exc, "violations", [])
            filtered_violations = getattr(exc, "filtered_violations", [])
            violation_context = [
                *collected_pattern_diagnostics(),
                *getattr(exc, "violation_context", []),
            ]
            return self._apply_policy(
                RuleResult(
                    name=rule_name,
                    passed=False,
                    violations=violations,
                    group=group_name,
                    since_date=getattr(exc, "since_date", since_date),
                    filtered_violations=filtered_violations,
                    violation_context=violation_context,
                    policy=policy,
                    allowed_imports=collected_allowed_imports(),
                    assertion=exc,
                ),
                policy,
            )
        except Exception as exc:  # noqa: BLE001
            return self._apply_policy(
                RuleResult(
                    name=rule_name,
                    passed=False,
                    error=exc,
                    group=group_name,
                    since_date=since_date,
                    violation_context=collected_pattern_diagnostics(),
                    policy=policy,
                ),
                policy,
            )

    def run_all(
        self,
        group_filter: str | None = None,
        workers: int = 1,
        rule_policies: dict[str, str] | None = None,
        *,
        rule_filter: Sequence[str] = (),
        project: Project | None = None,
    ) -> list[RuleResult]:
        """Execute all registered rules and collect results.

        With ``project``, the rules run against that project instead of the
        one currently active (or loaded with ``load_project()``).
        """
        if project is not None:
            with using_project(project):
                return self.run_all(group_filter, workers, rule_policies, rule_filter=rule_filter)
        entries = [
            (func, group_name)
            for func, group_name in self._entries
            if (group_filter is None or group_name == group_filter)
            and (not rule_filter or getattr(func, "_rule_name", func.__name__) in rule_filter)
        ]
        policies = [
            (rule_policies or {}).get(getattr(func, "_rule_name", func.__name__), "error")
            for func, _group_name in entries
        ]
        if workers <= 1:
            return _fill_import_kinds(
                [
                    self._run_entry(func, group_name, policy)
                    for (func, group_name), policy in zip(entries, policies, strict=True)
                ]
            )
        with ThreadPoolExecutor(max_workers=workers) as executor:
            # Each task gets its own copy of the caller's context so worker
            # threads check the same project as the caller.
            futures = [
                executor.submit(
                    contextvars.copy_context().run,
                    self._run_entry,
                    func,
                    group_name,
                    policy,
                )
                for (func, group_name), policy in zip(entries, policies, strict=True)
            ]
            return _fill_import_kinds([future.result() for future in futures])

    @property
    def groups(self) -> list[str]:
        """The group names rules are registered under, sorted, without repeats."""
        return sorted({group_name for _func, group_name in self._entries if group_name})

    @property
    def rules(self) -> list[RuleFn]:
        """The registered rule functions, in registration order."""
        return list(self._rules)


registry = RuleRegistry()
"""The default registry ``@rule`` adds to when no other registry is active."""

_active_registry: contextvars.ContextVar[RuleRegistry | None] = contextvars.ContextVar(
    "archetype_active_registry", default=None
)


def active_registry() -> RuleRegistry:
    """Return the registry ``@rule`` and ``use()`` currently register into."""
    return _active_registry.get() or registry


@contextmanager
def using_registry(target: RuleRegistry) -> Iterator[RuleRegistry]:
    """Make ``@rule`` and ``use()`` register into ``target`` inside the block."""
    token = _active_registry.set(target)
    try:
        yield target
    finally:
        _active_registry.reset(token)


def _make_rule(
    name: str,
    func: RuleFn,
    *,
    group_name: str | None,
    timeout: float | None = None,
) -> RuleFn:
    """Turn ``func`` into a rule named ``name`` without registering it.

    ``@rule`` registers the result at once; presets hand theirs to ``use()``.
    """
    setattr(func, "_rule_name", name)
    setattr(func, "_group", group_name)
    setattr(func, "_timeout", timeout)

    @wraps(func)
    def wrapped() -> None | RuleResult:
        return _invoke(func)

    setattr(wrapped, "_rule_name", name)
    setattr(wrapped, "_group", group_name)
    setattr(wrapped, "_timeout", timeout)
    if getattr(func, "_skipped", False):
        setattr(wrapped, "_skipped", True)
        setattr(wrapped, "_skip_reason", getattr(func, "_skip_reason", None))
    if getattr(func, "_since_date", None) is not None:
        setattr(wrapped, "_since_date", getattr(func, "_since_date"))
    return wrapped


def rule(name: str, *, timeout: float | None = None) -> Callable[[RuleFn], RuleFn]:
    """Decorator for registering architecture rules with a display name."""

    def decorator(func: RuleFn) -> RuleFn:
        wrapped = _make_rule(name, func, group_name=_get_current_group(), timeout=timeout)
        active_registry().register(wrapped)
        return wrapped

    return decorator


def _rule_candidates(source: object) -> list[object]:
    if isinstance(source, ModuleType):
        return list(vars(source).values())
    if callable(source):
        return [source]
    if isinstance(source, Iterable):
        return list(source)
    raise TypeError(
        "use() expects a module, a rule function, or an iterable of rule "
        f"functions, got {type(source).__name__}."
    )


def use(*sources: object) -> None:
    """Register rules exported by one or more shared rule modules or packages.

    This is how a project adopts a shared, installable rule pack (for
    example an internal ``acme_archetype_rules`` package published for use
    across many repositories) instead of copy-pasting the same rules into
    every ``architecture.py``:

        from acme_archetype_rules import base_rules
        from archetype.rule import use

        use(base_rules)

    Each argument may be a module (every ``@rule``-decorated function found
    in it is registered), a single rule function, or an iterable of rule
    functions, such as a preset from :mod:`archetype.presets`:

        from archetype.presets import layered

        use(layered(["api", "services", "db"], root="myapp"))

    Unlike a bare ``import``, calling ``use()`` is safe to repeat: Python
    only executes a module's top-level code — including ``@rule``
    decorators — the first time it is imported in a process. A bare import
    of a shared rule module would silently register no rules on any later
    load that reuses Python's module cache (for example, a monorepo's
    pytest plugin collecting a second ``architecture.py`` file after
    clearing the registry). ``use()`` re-registers the already-decorated
    functions directly, independent of whether Python re-executed the
    module.

    A shared rule's severity can still be overridden per project through
    the normal ``archetype.toml`` per-rule ``policy`` setting, matched by
    the rule's registered name — the same mechanism used for local rules.
    """
    for source in sources:
        for candidate in _rule_candidates(source):
            if callable(candidate) and hasattr(candidate, "_rule_name"):
                active_registry().register(candidate)


def warn(func: RuleFn) -> RuleFn:
    """Decorator that turns assertion violations into non-blocking warnings."""

    @wraps(func)
    def wrapped() -> None | RuleResult:
        rule_name = getattr(
            wrapped,
            "_rule_name",
            getattr(func, "_rule_name", func.__name__),
        )
        try:
            outcome = _invoke(func)
            if isinstance(outcome, RuleResult) and outcome.since_date is not None:
                outcome.name = rule_name
                outcome.is_warning = True
                outcome.warned = not outcome.passed
                return outcome
            return RuleResult(name=rule_name, passed=True, is_warning=True)
        except AssertionError as exc:
            violations = getattr(exc, "violations", [])
            violation_context = getattr(exc, "violation_context", [])
            return RuleResult(
                name=rule_name,
                passed=False,
                violations=violations,
                violation_context=violation_context,
                warned=True,
                is_warning=True,
                since_date=getattr(exc, "since_date", None),
                filtered_violations=getattr(exc, "filtered_violations", []),
            )

    return wrapped


def skip(
    func: RuleFn | str | None = None,
    *,
    reason: str | None = None,
) -> RuleFn | Callable[[RuleFn], RuleFn]:
    """Decorator that marks a rule as temporarily skipped."""

    skip_reason = reason
    if isinstance(func, str) and reason is None:
        skip_reason = func

    def decorator(rule_func: RuleFn) -> RuleFn:
        @wraps(rule_func)
        def wrapped() -> RuleResult:
            rule_name = getattr(
                wrapped,
                "_rule_name",
                getattr(rule_func, "_rule_name", rule_func.__name__),
            )
            return RuleResult(
                name=rule_name,
                passed=True,
                skipped=True,
                skip_reason=skip_reason,
                violations=[],
            )

        setattr(wrapped, "_skipped", True)
        setattr(wrapped, "_skip_reason", skip_reason)
        return wrapped

    if callable(func):
        return decorator(func)
    return decorator


def _today() -> date:
    return date.today()


def escalate(warn_until: str) -> Callable[[RuleFn], RuleFn]:
    """Decorator that turns a rule into a warning until a deadline date, then
    into a hard failure automatically from that date onward.

    This lets a new, org-wide rule be rolled out on a schedule instead of
    blocking every existing violation the moment the rule is added:

        @rule("no-legacy-imports")
        @escalate(warn_until="2026-11-01")
        def no_legacy_imports() -> None:
            imports("myapp").must_not_import("myapp.legacy")

    Through 2026-11-01 (inclusive), violations are reported as warnings —
    visible in output, but they do not fail the exit code, same as
    ``@warn``. From 2026-11-02 onward, the exact same rule starts failing
    the build on any remaining violation, with no code or config change
    required on that date.

    Unlike manually flipping a rule's `archetype.toml` policy from
    ``"warning"`` to ``"error"`` on the deadline, the transition happens on
    its own — there's no step to forget, and every project depending on a
    shared rule package (see :func:`use`) escalates on the same date.

    `warn_until` must be an ISO ``YYYY-MM-DD`` date string.
    """
    deadline = parse_date_string(warn_until)

    def decorator(func: RuleFn) -> RuleFn:
        setattr(func, "_escalate_until", warn_until)

        @wraps(func)
        def wrapped() -> None | RuleResult:
            rule_name = getattr(
                wrapped,
                "_rule_name",
                getattr(func, "_rule_name", func.__name__),
            )
            in_grace_period = _today() <= deadline

            try:
                outcome = _invoke(func)
            except AssertionError as exc:
                if not in_grace_period:
                    raise
                violations = getattr(exc, "violations", [])
                violation_context = getattr(exc, "violation_context", [])
                return RuleResult(
                    name=rule_name,
                    passed=False,
                    violations=violations,
                    violation_context=violation_context,
                    warned=True,
                    is_warning=True,
                    escalate_date=warn_until,
                    since_date=getattr(exc, "since_date", None),
                    filtered_violations=getattr(exc, "filtered_violations", []),
                )

            if isinstance(outcome, RuleResult):
                if outcome.escalate_date is None:
                    outcome.escalate_date = warn_until
                return outcome

            return RuleResult(name=rule_name, passed=True, escalate_date=warn_until)

        setattr(wrapped, "_escalate_until", warn_until)
        return wrapped

    return decorator


def since(date_str: str) -> Callable[[RuleFn], RuleFn]:
    """Decorator that scopes rule violations to files modified after date_str."""
    parse_date_string(date_str)

    def decorator(func: RuleFn) -> RuleFn:
        setattr(func, "_since_date", date_str)

        def scope_violations(
            violations: list[Violation],
        ) -> tuple[list[Violation], list[Violation]]:
            project = get_current_project()
            # Not ``project.root``: that is ``src/`` in a src layout, and a
            # violation in a top-level module beside it would count as old.
            project_root = (
                (project.project_root or project.root) if project is not None else None
            )

            recent_files = (
                get_files_modified_after(
                    date_str,
                    project_root,
                    exclude_patterns=project.exclude_patterns,
                )
                if project_root is not None
                else None
            )

            scoped_violations = []
            filtered_violations = []
            for violation in violations:
                violation_file = Path(violation.file)
                if not violation_file.is_absolute() and project_root is not None:
                    violation_path = (project_root / violation_file).resolve()
                else:
                    violation_path = violation_file.resolve()

                if recent_files is None or violation_path in recent_files:
                    scoped_violations.append(violation)
                else:
                    filtered_violations.append(violation)
            return scoped_violations, filtered_violations

        @wraps(func)
        def wrapped() -> None | RuleResult:
            rule_name = getattr(
                wrapped,
                "_rule_name",
                getattr(func, "_rule_name", func.__name__),
            )
            try:
                outcome = _invoke(func)
            except AssertionError as exc:
                violations = getattr(exc, "violations", [])
                scoped_violations, filtered_violations = scope_violations(violations)

                if not scoped_violations:
                    return RuleResult(
                        name=rule_name,
                        passed=True,
                        since_date=date_str,
                        filtered_violations=filtered_violations,
                    )

                filtered_exc = ArchitectureViolation(str(exc))
                setattr(filtered_exc, "violations", scoped_violations)
                setattr(filtered_exc, "since_date", date_str)
                setattr(filtered_exc, "filtered_violations", filtered_violations)
                setattr(
                    filtered_exc,
                    "violation_context",
                    getattr(exc, "violation_context", []),
                )
                raise filtered_exc from None

            if isinstance(outcome, RuleResult):
                if outcome.since_date is None:
                    outcome.since_date = date_str
                if outcome.violations:
                    scoped, filtered = scope_violations(outcome.violations)
                    outcome.violations = scoped
                    outcome.filtered_violations.extend(filtered)
                    if not scoped:
                        outcome.passed = True
                        outcome.warned = False
                return outcome

            return RuleResult(name=rule_name, passed=True, since_date=date_str)

        setattr(wrapped, "_since_date", date_str)
        return wrapped

    return decorator

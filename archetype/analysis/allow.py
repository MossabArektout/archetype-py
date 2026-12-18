"""Per-import exceptions: ``Allow`` and the bookkeeping rules use for it.

A rule that takes ``allow=[Allow(source, target, reason=...)]`` does not
report an import from a module matching ``source`` to one matching
``target``. Every exception needs a reason, and an exception that no longer
matches any import the rule would report is flagged as stale, so the list
cannot quietly rot.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import networkx as nx

from archetype.analysis.imports import (
    EXTERNAL_IMPORTS_KEY,
    edge_import_sites,
    external_import_sites,
    external_imports,
)
from archetype.analysis.models import AllowedImport, Violation
from archetype.analysis.pattern import (
    matches_pattern,
    record_diagnostic,
    validate_pattern,
)


@dataclass(frozen=True)
class Allow:
    """An import a rule permits, with the reason it is permitted.

    ``source`` and ``target`` are module patterns, with the same wildcards as
    everywhere else: ``Allow("myapp.api.health", "myapp.db.ping", reason=...)``
    allows that one import, ``Allow("myapp.api.**", "myapp.db", reason=...)``
    allows any module under ``myapp.api`` to import ``myapp.db`` or its
    submodules. ``target`` can also name a standard library or third-party
    module. ``reason`` is required.
    """

    source: str
    target: str
    reason: str = ""

    def __post_init__(self) -> None:
        for name, value in (("source", self.source), ("target", self.target)):
            if not isinstance(value, str):
                raise TypeError(
                    f"Allow() {name} must be a module pattern string, "
                    f"not {type(value).__name__}."
                )
            validate_pattern(value)
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError(
                f"{self.label()} needs a reason that says why the import is allowed, "
                f"for example {self.label()[:-1]}, reason=\"health check pings the database\")."
            )

    def label(self) -> str:
        """``Allow('source', 'target')``, for messages."""
        return f"Allow({self.source!r}, {self.target!r})"

    def matches(self, source: str, target: str) -> bool:
        """Return whether this exception covers ``source`` importing ``target``."""
        return matches_pattern(source, self.source) and matches_pattern(target, self.target)


# Allowed imports recorded while evaluating one rule. Thread-local, like the
# pattern diagnostics: rules running in worker threads each keep their own.
_allow_state = threading.local()


def clear_allowed_imports() -> None:
    """Forget the allowed imports recorded for the previous rule."""
    setattr(_allow_state, "allowed", [])


def get_allowed_imports() -> list[AllowedImport]:
    """Return the allowed imports recorded while evaluating the current rule."""
    return list(getattr(_allow_state, "allowed", []))


def _record(item: AllowedImport) -> None:
    allowed = getattr(_allow_state, "allowed", None)
    if allowed is None:
        allowed = []
        setattr(_allow_state, "allowed", allowed)
    if item not in allowed:
        allowed.append(item)


def _site_location(site: dict[str, Any]) -> tuple[Path, int]:
    file_attr = site.get("file")
    try:
        line = int(site.get("line") or 0)
    except (TypeError, ValueError):
        line = 0
    return (Path(str(file_attr)) if file_attr else Path("<unknown>")), line


def _reachable(graph: nx.DiGraph, start: Iterable[str], *, reverse: bool) -> set[str]:
    """``start`` plus every node reachable from it (or reaching it, if ``reverse``)."""
    seen = {node for node in start if node in graph}
    queue = deque(seen)
    step = graph.predecessors if reverse else graph.successors
    while queue:
        for neighbor in step(queue.popleft()):
            if neighbor not in seen:
                seen.add(neighbor)
                queue.append(neighbor)
    return seen


def _package_ancestors(module_name: str) -> list[str]:
    parts = module_name.split(".")
    return [".".join(parts[:index]) for index in range(1, len(parts))]


class Allowances:
    """The ``allow=`` exceptions of one rule call.

    Rules filter their violations through :meth:`split`, or search a graph
    without the allowed imports from :meth:`without_allowed`, and call
    :meth:`report_stale` once at the end.
    """

    def __init__(self, allow: Iterable[Allow] | None, *, method: str) -> None:
        if allow is None:
            self._items: tuple[Allow, ...] = ()
        elif isinstance(allow, (Allow, str)):
            raise TypeError(
                f"{method}() allow must be a list of Allow exceptions: "
                "use allow=[Allow(source, target, reason=...)]."
            )
        else:
            items = tuple(allow)
            for item in items:
                if not isinstance(item, Allow):
                    raise TypeError(
                        f"{method}() allow takes Allow exceptions, not "
                        f"{type(item).__name__}: use Allow(source, target, reason=...)."
                    )
            self._items = items
        self._used: set[int] = set()

    def __bool__(self) -> bool:
        return bool(self._items)

    def _find(self, source: str, target: str) -> int | None:
        for index, item in enumerate(self._items):
            if item.matches(source, target):
                return index
        return None

    def split(self, violations: Iterable[Violation]) -> list[Violation]:
        """Return the violations no exception allows; record the allowed ones."""
        if not self._items:
            return list(violations)
        kept: list[Violation] = []
        for violation in violations:
            index = (
                self._find(violation.module, violation.target)
                if violation.target
                else None
            )
            if index is None:
                kept.append(violation)
                continue
            self._used.add(index)
            _record(
                AllowedImport(
                    module=violation.module,
                    target=violation.target or "",
                    file=violation.file,
                    line=violation.line,
                    reason=self._items[index].reason,
                )
            )
        return kept

    def without_allowed(self, graph: nx.DiGraph) -> nx.DiGraph:
        """A copy of ``graph`` without the imports an exception allows.

        Chain searches run on this copy, so an allowed import is not a step
        of any reported chain. Local and external imports are both removed.
        Returns ``graph`` itself when there are no exceptions.
        """
        if not self._items:
            return graph
        filtered = graph.copy()
        filtered.remove_edges_from(
            [(source, target) for source, target in graph.edges if self._find(source, target) is not None]
        )
        external = external_imports(graph)
        if external:
            filtered.graph[EXTERNAL_IMPORTS_KEY] = {
                source: {
                    target: data
                    for target, data in targets.items()
                    if self._find(source, target) is None
                }
                for source, targets in external.items()
            }
        return filtered

    def note_chain_imports(
        self,
        graph: nx.DiGraph,
        dependencies: nx.DiGraph,
        *,
        sources: Iterable[str],
        targets: Iterable[str],
        external_targets: Iterable[str] = (),
    ) -> None:
        """Record the allowed imports that lie on a chain from ``sources`` to ``targets``.

        Used by rules that search import chains on :meth:`without_allowed`.
        ``graph`` is the unfiltered import graph and ``dependencies`` its
        expanded dependency graph. An exception counts as used when it
        matches an import that some chain from a source to a target could
        pass through; one that matches no such import is stale.
        """
        if not self._items:
            return
        external = external_imports(graph)
        external_target_set = set(external_targets)
        reach_from = _reachable(dependencies, sources, reverse=False)
        chain_ends = set(targets) | {
            importer
            for importer, imported in external.items()
            if any(name in external_target_set for name in imported)
        }
        reach_to = _reachable(dependencies, chain_ends, reverse=True)

        for source, target in graph.edges:
            if source not in reach_from:
                continue
            if target not in reach_to and not any(
                ancestor in reach_to for ancestor in _package_ancestors(target)
            ):
                continue
            index = self._find(source, target)
            if index is None:
                continue
            self._used.add(index)
            for site in edge_import_sites(graph, source, target):
                self._record_site(source, target, site, index)

        for source, imported in external.items():
            if source not in reach_from:
                continue
            for target in imported:
                if target not in external_target_set:
                    continue
                index = self._find(source, target)
                if index is None:
                    continue
                self._used.add(index)
                for site in external_import_sites(graph, source, target):
                    self._record_site(source, target, site, index)

    def _record_site(self, source: str, target: str, site: dict[str, Any], index: int) -> None:
        file_path, line = _site_location(site)
        _record(
            AllowedImport(
                module=source,
                target=target,
                file=file_path,
                line=line,
                reason=self._items[index].reason,
            )
        )

    def report_stale(self) -> None:
        """Record a diagnostic for every exception that allowed nothing."""
        for index, item in enumerate(self._items):
            if index not in self._used:
                record_diagnostic(
                    f"Stale exception: {item.label()} matches no import this rule "
                    "reports. Remove it."
                )

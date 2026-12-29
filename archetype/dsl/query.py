"""Query API for selecting modules and asserting dependency constraints."""

from __future__ import annotations

import sys
import types
import weakref
from collections import deque
from collections.abc import Callable, Iterable
from functools import lru_cache
from importlib.metadata import packages_distributions
from pathlib import Path

import networkx as nx

from archetype.analysis.allow import Allow, Allowances, _reachable
from archetype.analysis.deadline import check_deadline
from archetype.analysis.imports import (
    edge_import_sites,
    external_import_sites,
    external_imports,
)
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import (
    _pattern_state as _pattern_state,
    _record_unmatched_pattern as _record_unmatched_pattern,
    clear_pattern_diagnostics as clear_pattern_diagnostics,
    find_matching_nodes,
    get_pattern_diagnostics as get_pattern_diagnostics,
    matches_pattern,
    validate_pattern,
)
from archetype.project import (
    Project,
    get_current_project,
    set_default_project,
)

# ``clear_pattern_diagnostics``, ``get_pattern_diagnostics``,
# ``_record_unmatched_pattern`` and ``_pattern_state`` are re-exported here
# for backwards compatibility; they now live in
# ``archetype.analysis.pattern`` so ``archetype.project`` can record
# unmatched ``Project.modules()`` patterns without importing this module
# (which would be an import cycle: ``dsl.query -> project -> dsl.query``).


def _not_loaded_project_message() -> str:
    return (
        "Archetype has not loaded a project yet.\n\n"
        "This usually means one of the following:\n"
        "  - You are calling imports() or module() outside of a @rule function\n"
        "  - You are running architecture.py directly with python architecture.py\n"
        "    instead of through archetype check or pytest\n\n"
        "To fix this, run your rules using one of these commands:\n"
        "  archetype check .\n"
        "  pytest\n\n"
        "To run the checks from Python code, use:\n"
        "  import archetype\n"
        "  report = archetype.run(\".\")"
    )


def current_project() -> Project:
    """Return the project the running rule is checking.

    Custom checks use this to read the import graph. Raises RuntimeError
    when called outside a check (no project is loaded).
    """
    project = get_current_project()
    if project is None or project.graph is None:
        raise RuntimeError(_not_loaded_project_message())
    return project


STDLIB = "stdlib"
"""Alias for every standard library module, usable in ``allow_external``."""


@lru_cache(maxsize=1)
def _installed_top_levels() -> frozenset[str]:
    """Top-level import names of the distributions installed in this Python.

    Read from package metadata only: nothing is imported.
    """
    try:
        return frozenset(packages_distributions())
    except Exception:  # noqa: BLE001 - broken metadata must not stop a check
        return frozenset()


def _external_names(graph: nx.DiGraph) -> list[str]:
    """Every external module imported anywhere in the project, sorted."""
    names: set[str] = set()
    for targets in external_imports(graph).values():
        names.update(targets)
    return sorted(names)


def _is_stdlib(module_name: str) -> bool:
    return module_name.split(".", 1)[0] in sys.stdlib_module_names


def _names_external_package(pattern: str, graph: nx.DiGraph, external_names: list[str]) -> bool:
    """Return whether ``pattern`` names a package outside the project.

    True when its first segment is a plain name that no local module uses,
    and that is a standard library module, imported somewhere in the
    project, or installed. A forbidden external package that nothing
    imports is the clean case, not a typo, so it gets no "matched 0
    modules" diagnostic.
    """
    top_level = pattern.split(".", 1)[0]
    if "*" in top_level:
        return False
    if any(node.split(".", 1)[0] == top_level for node in graph.nodes):
        return False
    return (
        top_level in sys.stdlib_module_names
        or any(name.split(".", 1)[0] == top_level for name in external_names)
        or top_level in _installed_top_levels()
    )


def _record_unmatched_target(pattern: str, graph: nx.DiGraph, *, role: str) -> None:
    """Record a target pattern that matched no local and no external module."""
    external_names = _external_names(graph)
    if _names_external_package(pattern, graph, external_names):
        return
    _record_unmatched_pattern(pattern, list(graph.nodes) + external_names, role=role)


def _external_violation_locations(
    graph: nx.DiGraph, source: str, target: str
) -> list[tuple[Path, int]]:
    """Return the ``(file, line)`` of every site where ``source`` imports external ``target``."""
    locations: list[tuple[Path, int]] = []
    for site in external_import_sites(graph, source, target):
        file_attr = site.get("file")
        try:
            line = int(site.get("line") or 0)
        except (TypeError, ValueError):
            line = 0
        locations.append((Path(str(file_attr)) if file_attr else Path("<unknown>"), line))
    return locations or [(Path("<unknown>"), 0)]


def load_project(
    project_root: Path,
    src_root: Path | None = None,
    no_cache: bool = False,
    exclude_patterns: tuple[str, ...] | list[str] | None = None,
    include_type_checking: bool = False,
    packages: list[str] | None = None,
) -> Project:
    """Load a project and make it the process-wide default for rules.

    Kept for scripts written before the instance-based API. New code should
    prefer ``archetype.run()`` or ``Project.load()`` with ``using_project()``,
    which do not change process-wide state.
    """
    project = Project.load(
        project_root,
        src_root=src_root,
        use_cache=not no_cache,
        exclude=exclude_patterns,
        include_type_checking=include_type_checking,
        packages=packages,
    )
    set_default_project(project)
    return project


def _edge_violation_location(
    graph: nx.DiGraph, source: str, target: str
) -> tuple[Path, int]:
    edge_data = graph.get_edge_data(source, target, default={})
    file_attr = edge_data.get("file")
    line_attr = edge_data.get("line")

    if file_attr:
        file_path = Path(str(file_attr))
    else:
        file_path = Path("<unknown>")

    try:
        line = int(line_attr or 0)
    except (TypeError, ValueError):
        line = 0

    return file_path, line


def _edge_violation_locations(
    graph: nx.DiGraph, source: str, target: str
) -> list[tuple[Path, int]]:
    """Return the ``(file, line)`` of every import site of ``source -> target``.

    Rules that flag a direct import report one violation per site, so a
    module that imports a forbidden target in three places gets three
    violations instead of one.
    """
    locations: list[tuple[Path, int]] = []
    for site in edge_import_sites(graph, source, target):
        file_attr = site.get("file")
        try:
            line = int(site.get("line") or 0)
        except (TypeError, ValueError):
            line = 0
        locations.append((Path(str(file_attr)) if file_attr else Path("<unknown>"), line))
    return locations or [_edge_violation_location(graph, source, target)]


def _dependency_graph(graph: nx.DiGraph) -> nx.DiGraph:
    """Return ``graph`` plus an edge to every package whose ``__init__.py`` runs.

    Importing a submodule runs the ``__init__.py`` of every package above it,
    so ``import pkg.child`` depends on ``pkg`` and on everything ``pkg``
    imports. The import graph keeps the imports as written, because that is
    what ``must_not_import()`` and the cycle checks report; the dependency
    checks expand it here instead of changing the graph itself.

    A module never depends on a package that contains it: ``pkg/a.py`` doing
    ``from . import b`` does not make ``pkg.a`` depend on what ``pkg``'s
    initializer imports, because the package is the module's own scope rather
    than something it reaches into. Only the packages above an imported
    submodule count.

    Building the copy costs one pass over the edges, so callers build it once
    per rule evaluation and pass it to every chain search they run.
    """
    expanded = graph.copy()
    for source, target, data in graph.edges(data=True):
        check_deadline()
        parts = target.split(".")
        for index in range(1, len(parts)):
            ancestor = ".".join(parts[:index])
            if ancestor == source or ancestor not in graph.nodes:
                continue
            if source.startswith(f"{ancestor}."):
                continue
            if not expanded.has_edge(source, ancestor):
                expanded.add_edge(source, ancestor, **data)
    return expanded


_EXPANDED_GRAPHS: weakref.WeakKeyDictionary[
    nx.DiGraph, tuple[tuple[int, int], nx.DiGraph]
] = weakref.WeakKeyDictionary()


def _expanded_graph(graph: nx.DiGraph) -> nx.DiGraph:
    """``_dependency_graph(graph)``, built once per import graph and then reused.

    Every ``must_not_depend_on()`` rule of a check runs on the same import
    graph, so expanding it again for each rule repeats the same work. The
    entry is dropped with the graph it was built from.

    The entry records the nodes and edges it was built from, and is rebuilt
    when either list changes, so a graph mutated after its first expansion
    is not answered from stale results, even when the counts stay the same.
    """
    shape = (tuple(graph.nodes), tuple(graph.edges))
    cached = _EXPANDED_GRAPHS.get(graph)
    if cached is not None and cached[0] == shape:
        return cached[1]
    expanded = _dependency_graph(graph)
    _EXPANDED_GRAPHS[graph] = (shape, expanded)
    return expanded


def _indirect_paths(
    graph: nx.DiGraph,
    source: str,
    *,
    declared: set[str],
    is_target: Callable[[str], bool],
) -> list[list[str]]:
    """Shortest import chains from source to target modules through undeclared ones.

    Used by the ``indirect=True`` mode of layer and independence rules. A
    chain may only pass through modules outside ``declared`` (the modules
    the rule names): a chain through a declared module is already reported
    as that module's own direct import. Direct imports from ``source`` are
    left out for the same reason. Returns one path per reachable target.

    ``graph`` must already be the expanded dependency graph from
    ``_dependency_graph()``; callers build it once and reuse it, because
    expanding it per module is quadratic on a large project.
    """
    parents: dict[str, str] = {source: source}
    queue: deque[str] = deque([source])
    paths: list[list[str]] = []
    while queue:
        check_deadline()
        node = queue.popleft()
        for successor in graph.successors(node):
            if successor in parents:
                continue
            parents[successor] = node
            if is_target(successor):
                if node != source:
                    path = [successor]
                    while path[-1] != source:
                        path.append(parents[path[-1]])
                    paths.append(path[::-1])
                continue
            if successor in declared:
                continue
            queue.append(successor)

    # A package and a module inside it are one dependency: the chain that
    # already reaches the module reports the package above it as well, so the
    # shorter chain to the package itself would only repeat it.
    targets = [path[-1] for path in paths]
    paths = [
        path
        for path in paths
        if not any(
            other != path[-1] and other.startswith(f"{path[-1]}.")
            for other in targets
        )
    ]
    return sorted(paths, key=lambda path: path[-1])


def _dependency_fingerprint(source: str, target: str) -> str:
    """Stable baseline identity for a dependency chain, independent of intermediate hops."""
    return f"{source} → {target}"


def _indirect_violation(graph: nx.DiGraph, path: list[str]) -> Violation:
    """A violation for an import chain, located at its first import.

    ``graph`` must already be the expanded dependency graph from
    ``_dependency_graph()``, the same one the path was found in.
    """
    violation_file, violation_line = _edge_violation_location(graph, path[0], path[1])
    return Violation(
        module=path[0],
        file=violation_file,
        line=violation_line,
        message=" → ".join(path),
        edge_files=_path_edge_files(graph, path),
        target=path[-1],
        fingerprint=_dependency_fingerprint(path[0], path[-1]),
    )


def _path_edge_files(graph: nx.DiGraph, nodes: list[str]) -> tuple[Path, ...]:
    """Return the file of every consecutive import edge along ``nodes``."""
    files: list[Path] = []
    for source, target in zip(nodes, nodes[1:], strict=False):
        file_path, _ = _edge_violation_location(graph, source, target)
        if file_path not in files:
            files.append(file_path)
    return tuple(files)


def _module_violation_location(module_name: str) -> tuple[Path, int]:
    """Resolve a module-level (not edge-level) violation to its defining file.

    Used by checks like fan_in_at_most()/fan_out_at_most() that flag a
    module for its overall shape rather than one specific import
    statement, so there is no single edge to point at. Line 0 signals a
    whole-file violation, the same convention _edge_violation_location()
    falls back to when an edge has no recorded line.
    """
    project = get_current_project()
    if project is not None and project.root is not None:
        file_path = project.module_file(module_name)
        if file_path is not None:
            return file_path, 0
    return Path("<unknown>"), 0


def _format_module_list(names: list[str], *, limit: int = 5) -> str:
    """Render a bounded, human-readable list of module names for messages."""
    ordered = sorted(names)
    if len(ordered) <= limit:
        return ", ".join(ordered)
    shown = ", ".join(ordered[:limit])
    return f"{shown}, and {len(ordered) - limit} more"


class ImportQuery:
    """Query object for evaluating import constraints on matched modules."""

    def __init__(self, pattern: str) -> None:
        self.pattern = pattern
        self.graph = current_project().graph
        graph_nodes = list(self.graph.nodes)
        self.matched_nodes = find_matching_nodes(pattern, graph_nodes)
        if not self.matched_nodes:
            _record_unmatched_pattern(pattern, graph_nodes, role="Source")

    def must_not_import(
        self, target_pattern: str, *, allow: Iterable[Allow] | None = None
    ) -> None:
        """Assert that matched source modules do not import modules matching target.

        ``target_pattern`` can also name a standard library or third-party
        package, for example ``must_not_import("sqlalchemy")``.

        ``allow`` lists imports to permit anyway, each with a reason:
        ``allow=[Allow("myapp.api.health", "myapp.db.ping", reason="...")]``.
        """
        allowances = Allowances(allow, method="must_not_import")
        violations: list[Violation] = []
        graph_nodes = list(self.graph.nodes)
        target_nodes = set(find_matching_nodes(target_pattern, graph_nodes))
        external_targets = set(
            find_matching_nodes(target_pattern, _external_names(self.graph))
        )
        if not target_nodes and not external_targets:
            _record_unmatched_target(target_pattern, self.graph, role="Target")

        external = external_imports(self.graph)
        for source in self.matched_nodes:
            check_deadline()
            found = [
                (target, _edge_violation_locations)
                for target in self.graph.successors(source)
                if target in target_nodes
            ]
            found += [
                (target, _external_violation_locations)
                for target in sorted(external.get(source, {}))
                if target in external_targets
            ]
            for target, locate in found:
                for violation_file, violation_line in locate(self.graph, source, target):
                    violations.append(
                        Violation(
                            module=source,
                            file=violation_file,
                            line=violation_line,
                            message=(
                                f"Module '{source}' must not import '{target_pattern}' "
                                f"(found import to '{target}')."
                            ),
                            target=target,
                        )
                    )

        violations = allowances.split(violations)
        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Forbidden imports found: {len(violations)} import(s) from "
                f"'{self.pattern}' to '{target_pattern}'."
            )
            setattr(exc, "violations", violations)
            raise exc

    def must_not_depend_on(
        self, target_pattern: str, *, allow: Iterable[Allow] | None = None
    ) -> None:
        """Assert that matched source modules do not transitively depend on target.

        Example:
            ```python
            # Fails only on direct edge source -> target.
            imports("myapp.api").must_not_import("myapp.db")

            # Fails when target is reachable through any dependency chain.
            imports("myapp.api").must_not_depend_on("myapp.db")
            ```

        A chain also follows the packages whose ``__init__.py`` runs: importing
        a submodule runs the initializer of every package above it, so a module
        that only imports ``pkg.child`` still depends on what ``pkg`` imports.

        ``target_pattern`` can also name a standard library or third-party
        package: the chain then ends at a local module that imports it, as in
        ``myapp.domain.order → myapp.infra.db → sqlalchemy``. Imports inside
        third-party packages are not followed.

        ``allow`` lists imports to permit anyway, each with a reason. An
        allowed import is left out of the search, so no reported chain passes
        through it; another chain to the same target is still reported.
        """
        allowances = Allowances(allow, method="must_not_depend_on")
        violations: list[Violation] = []
        graph_nodes = list(self.graph.nodes)
        target_nodes = find_matching_nodes(target_pattern, graph_nodes)
        external_targets = set(
            find_matching_nodes(target_pattern, _external_names(self.graph))
        )
        if not target_nodes and not external_targets:
            _record_unmatched_target(target_pattern, self.graph, role="Target")

        filtered = allowances.without_allowed(self.graph)
        # A filtered copy is new on every call, so caching it would never hit;
        # only the unfiltered graph is shared between rules.
        if allowances:
            dependencies = _dependency_graph(filtered)
        else:
            dependencies = _expanded_graph(filtered)
        if allowances:
            allowances.note_chain_imports(
                self.graph,
                _expanded_graph(self.graph),
                sources=self.matched_nodes,
                targets=target_nodes,
                external_targets=external_targets,
            )
        if external_targets:
            violations.extend(
                self._external_dependency_violations(dependencies, external_targets)
            )
        # One search backwards from every target finds the sources worth a
        # search of their own; when the rule holds, there are none.
        reaches_target = _reachable(dependencies, target_nodes, reverse=True)
        for source in self.matched_nodes:
            check_deadline()
            if source not in reaches_target:
                continue
            reachable = nx.descendants(dependencies, source)
            for target in target_nodes:
                check_deadline()
                if target not in reachable:
                    continue
                path = nx.shortest_path(dependencies, source=source, target=target)
                violation_file, violation_line = _edge_violation_location(
                    dependencies,
                    path[0],
                    path[1],
                )
                violations.append(
                    Violation(
                        module=source,
                        file=violation_file,
                        line=violation_line,
                        message=" → ".join(path),
                        edge_files=_path_edge_files(dependencies, path),
                        target=target,
                        fingerprint=_dependency_fingerprint(source, target),
                    )
                )

        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Forbidden transitive dependencies found: {len(violations)} path(s) from "
                f"'{self.pattern}' to '{target_pattern}'."
            )
            setattr(exc, "violations", violations)
            raise exc

    def _external_dependency_violations(
        self, dependencies: nx.DiGraph, external_targets: set[str]
    ) -> list[Violation]:
        """One violation per source and external target it reaches, by the shortest chain."""
        # Read from the dependency graph, not self.graph: it leaves out the
        # external imports an Allow exception permits.
        external = external_imports(dependencies)
        importers = [
            importer
            for importer, imported in external.items()
            if not external_targets.isdisjoint(imported)
        ]
        reaches_target = _reachable(dependencies, importers, reverse=True)
        violations: list[Violation] = []
        for source in self.matched_nodes:
            check_deadline()
            if source not in reaches_target:
                continue
            # Paths in breadth-first order, so the first importer found for a
            # target is the one with the shortest chain.
            paths = nx.single_source_shortest_path(dependencies, source)
            chains: dict[str, list[str]] = {}
            for importer, path in sorted(paths.items(), key=lambda item: len(item[1])):
                for target in sorted(external.get(importer, {})):
                    if target in external_targets and target not in chains:
                        chains[target] = path
            for target, path in sorted(chains.items()):
                importer = path[-1]
                if len(path) == 1:
                    violation_file, violation_line = _external_violation_locations(
                        self.graph, source, target
                    )[0]
                else:
                    violation_file, violation_line = _edge_violation_location(
                        dependencies, path[0], path[1]
                    )
                edge_files = list(_path_edge_files(dependencies, path))
                import_file = _external_violation_locations(self.graph, importer, target)[0][0]
                if import_file not in edge_files:
                    edge_files.append(import_file)
                violations.append(
                    Violation(
                        module=source,
                        file=violation_file,
                        line=violation_line,
                        message=" → ".join([*path, target]),
                        edge_files=tuple(edge_files),
                        target=target,
                        fingerprint=_dependency_fingerprint(source, target),
                    )
                )
        return violations

    def has_no_cycles(self) -> None:
        """Assert that the matched module set has no directed import cycles."""
        subgraph = self.graph.subgraph(self.matched_nodes)
        try:
            cycle_edges = nx.find_cycle(subgraph, orientation="original")
        except nx.NetworkXNoCycle:
            return

        cycle_nodes = [edge[0] for edge in cycle_edges]
        cycle_nodes.append(cycle_edges[0][0])
        chain = " -> ".join(cycle_nodes)
        violation_file, violation_line = _edge_violation_location(
            self.graph,
            cycle_edges[0][0],
            cycle_edges[0][1],
        )
        exc = ArchitectureViolation(f"Import cycle detected: {chain}")
        setattr(
            exc,
            "violations",
            [
                Violation(
                    module=cycle_edges[0][0],
                    file=violation_file,
                    line=violation_line,
                    message=chain,
                    edge_files=_path_edge_files(self.graph, cycle_nodes),
                    target=cycle_edges[0][1],
                )
            ],
        )
        raise exc

    def must_only_import_from(
        self,
        *allowed_patterns: str,
        allow_external: Iterable[str] | None = None,
        allow: Iterable[Allow] | None = None,
    ) -> None:
        """Assert that matched source modules import only from allowed targets.

        ``allowed_patterns`` name the project's own modules. Imports of the
        standard library and third-party packages are not checked, unless
        ``allow_external`` is given: then every external import must match
        one of its patterns. ``"stdlib"`` stands for the whole standard
        library, so ``allow_external=["stdlib", "pydantic"]`` allows the
        standard library and pydantic and nothing else, and
        ``allow_external=[]`` allows no external import at all.

        ``allow`` lists single imports to permit anyway, each with a reason:
        ``allow=[Allow("myapp.domain.clock", "myapp.infra.time", reason="...")]``.
        """
        allowances = Allowances(allow, method="must_only_import_from")
        violations: list[Violation] = []
        allowed_nodes: set[str] = set()
        graph_nodes = list(self.graph.nodes)
        for allowed_pattern in allowed_patterns:
            matches = find_matching_nodes(allowed_pattern, graph_nodes)
            if not matches:
                _record_unmatched_pattern(allowed_pattern, graph_nodes, role="Allowed")
            allowed_nodes.update(matches)

        external_allowlist: list[str] | None = None
        if allow_external is not None:
            if isinstance(allow_external, str):
                raise TypeError(
                    "must_only_import_from() allow_external must be a list of "
                    f"patterns, not a string: use allow_external=[{allow_external!r}]."
                )
            external_allowlist = list(allow_external)
            for allowed_pattern in external_allowlist:
                if allowed_pattern != STDLIB:
                    validate_pattern(allowed_pattern)
            violations.extend(self._disallowed_external_imports(external_allowlist))

        for source in self.matched_nodes:
            check_deadline()
            for target in self.graph.successors(source):
                if target not in allowed_nodes:
                    for violation_file, violation_line in _edge_violation_locations(
                        self.graph, source, target
                    ):
                        violations.append(
                            Violation(
                                module=source,
                                file=violation_file,
                                line=violation_line,
                                message=f"Module '{source}' imports disallowed module '{target}'.",
                                target=target,
                            )
                        )

        violations = allowances.split(violations)
        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Disallowed imports found for '{self.pattern}': {len(violations)} import(s)."
            )
            allowed_summary = ", ".join(allowed_patterns) if allowed_patterns else "<none>"
            context = [f"Allowed imports for '{self.pattern}': {allowed_summary}."]
            if external_allowlist is not None:
                external_summary = ", ".join(external_allowlist) or "<none>"
                context.append(
                    f"Allowed external imports for '{self.pattern}': {external_summary}."
                )
            setattr(exc, "violation_context", context)
            setattr(exc, "violations", violations)
            raise exc

    def _disallowed_external_imports(self, allowlist: list[str]) -> list[Violation]:
        """Violations for external imports of matched modules not in ``allowlist``."""
        allow_stdlib = STDLIB in allowlist
        patterns = [pattern for pattern in allowlist if pattern != STDLIB]
        external = external_imports(self.graph)
        violations: list[Violation] = []
        for source in self.matched_nodes:
            check_deadline()
            for target in sorted(external.get(source, {})):
                if allow_stdlib and _is_stdlib(target):
                    continue
                if any(matches_pattern(target, pattern) for pattern in patterns):
                    continue
                for violation_file, violation_line in _external_violation_locations(
                    self.graph, source, target
                ):
                    violations.append(
                        Violation(
                            module=source,
                            file=violation_file,
                            line=violation_line,
                            message=(
                                f"Module '{source}' imports external module '{target}', "
                                "which allow_external does not list."
                            ),
                            target=target,
                        )
                    )
        return violations

    def max_depth(self, max_segments: int, *, allow: Iterable[Allow] | None = None) -> None:
        """Assert that matched source modules import nothing nested deeper
        than max_segments dotted segments.

        Example:
            ```python
            # Forbid reaching more than 3 packages deep from anywhere.
            imports("**").max_depth(3)
            ```

        A target's depth is its dotted-name segment count, so
        "myapp.billing" is depth 2 and "myapp.billing.internal.db" is
        depth 4. Use public_api(...) instead when the allowed depth
        should vary per package based on a declared __all__.

        ``allow`` lists imports to permit anyway, each with a reason.
        """
        if max_segments < 1:
            raise ValueError("max_depth() requires max_segments >= 1.")

        allowances = Allowances(allow, method="max_depth")
        violations: list[Violation] = []
        for source in self.matched_nodes:
            check_deadline()
            for target in self.graph.successors(source):
                depth = target.count(".") + 1
                if depth <= max_segments:
                    continue
                for violation_file, violation_line in _edge_violation_locations(
                    self.graph, source, target
                ):
                    violations.append(
                        Violation(
                            module=source,
                            file=violation_file,
                            line=violation_line,
                            message=(
                                f"Import depth violation: '{source}' imports '{target}' "
                                f"({depth} segments deep), exceeding the maximum of "
                                f"{max_segments}."
                            ),
                            target=target,
                        )
                    )

        violations = allowances.split(violations)
        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Import depth exceeded by {len(violations)} import(s) from '{self.pattern}'."
            )
            setattr(exc, "violations", violations)
            raise exc

    def fan_in_at_most(self, max_count: int) -> None:
        """Assert that no matched module is imported by more than max_count
        other modules (its fan-in).

        A high fan-in on a low-level utility is normal; a high fan-in on a
        module that is supposed to be an implementation detail is often a
        sign it has quietly become a hidden hub everything depends on.
        """
        if max_count < 0:
            raise ValueError("fan_in_at_most() requires max_count >= 0.")

        violations: list[Violation] = []
        for node in self.matched_nodes:
            check_deadline()
            importers = list(self.graph.predecessors(node))
            count = len(importers)
            if count <= max_count:
                continue
            violation_file, violation_line = _module_violation_location(node)
            violations.append(
                Violation(
                    module=node,
                    file=violation_file,
                    line=violation_line,
                    message=(
                        f"Fan-in violation: '{node}' is imported by {count} module(s) "
                        f"({_format_module_list(importers)}), exceeding the maximum "
                        f"of {max_count}."
                    ),
                )
            )

        if violations:
            exc = ArchitectureViolation(
                f"Fan-in exceeded for {len(violations)} module(s) matching '{self.pattern}'."
            )
            setattr(exc, "violations", violations)
            raise exc

    def fan_out_at_most(self, max_count: int) -> None:
        """Assert that no matched module imports more than max_count other
        modules (its fan-out).

        A high fan-out often means a module is doing too much and is
        coupled to more of the system than it should be.
        """
        if max_count < 0:
            raise ValueError("fan_out_at_most() requires max_count >= 0.")

        violations: list[Violation] = []
        for node in self.matched_nodes:
            check_deadline()
            dependencies = list(self.graph.successors(node))
            count = len(dependencies)
            if count <= max_count:
                continue
            violation_file, violation_line = _module_violation_location(node)
            violations.append(
                Violation(
                    module=node,
                    file=violation_file,
                    line=violation_line,
                    message=(
                        f"Fan-out violation: '{node}' imports {count} module(s) "
                        f"({_format_module_list(dependencies)}), exceeding the "
                        f"maximum of {max_count}."
                    ),
                )
            )

        if violations:
            exc = ArchitectureViolation(
                f"Fan-out exceeded for {len(violations)} module(s) matching '{self.pattern}'."
            )
            setattr(exc, "violations", violations)
            raise exc


def imports(pattern: str) -> ImportQuery:
    """Create an import query rooted at the provided module/package pattern."""
    validate_pattern(pattern)
    return ImportQuery(pattern)


def _set_legacy_field(name: str, value: object) -> None:
    project = get_current_project()
    if project is None:
        if value is None:
            return
        project = Project(graph=None, root=None, project_root=None)  # type: ignore[arg-type]
        set_default_project(project)
    setattr(project, name, value)


class _QueryModule(types.ModuleType):
    """Keeps the pre-``Project`` private globals readable and writable.

    ``_current_graph``, ``_current_root``, ``_project_root`` and
    ``_exclude_patterns`` used to be module globals. They now read from (and
    write to) the active project, so older code that touched them directly
    keeps working.
    """

    @property
    def _current_graph(self) -> nx.DiGraph | None:
        project = get_current_project()
        return project.graph if project is not None else None

    @_current_graph.setter
    def _current_graph(self, value: nx.DiGraph | None) -> None:
        _set_legacy_field("graph", value)

    @property
    def _current_root(self) -> Path | None:
        project = get_current_project()
        return project.root if project is not None else None

    @_current_root.setter
    def _current_root(self, value: Path | None) -> None:
        _set_legacy_field("root", value)

    @property
    def _project_root(self) -> Path | None:
        project = get_current_project()
        return project.project_root if project is not None else None

    @_project_root.setter
    def _project_root(self, value: Path | None) -> None:
        _set_legacy_field("project_root", value)

    @property
    def _exclude_patterns(self) -> tuple[str, ...]:
        project = get_current_project()
        return project.exclude_patterns if project is not None else ()

    @_exclude_patterns.setter
    def _exclude_patterns(self, value: tuple[str, ...]) -> None:
        _set_legacy_field("exclude_patterns", tuple(value or ()))


sys.modules[__name__].__class__ = _QueryModule

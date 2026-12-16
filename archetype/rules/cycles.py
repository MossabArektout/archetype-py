"""Built-in rule for detecting circular imports in the project graph."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import islice

import networkx as nx

from archetype.analysis.deadline import check_deadline
import archetype.dsl.query as query_module
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import find_matching_nodes

# The number of distinct cycles grows exponentially in a tangled graph (a
# 100-module package can have millions), so enumeration stops here instead of
# hanging. Projects below the cap get exactly the full list, as before.
MAX_REPORTED_CYCLES = 1000


def _checking_deadline(cycles: Iterator[list[str]]) -> Iterator[list[str]]:
    """Yield cycles, stopping once a timed-out rule's deadline has passed."""
    for cycle in cycles:
        check_deadline()
        yield cycle


def _normalize_cycle(cycle: list[str]) -> tuple[str, ...]:
    """Normalize a cycle by rotating to its alphabetically first module."""
    if not cycle:
        return ()
    min_module = min(cycle)
    min_index = cycle.index(min_module)
    rotated = cycle[min_index:] + cycle[:min_index]
    return tuple(rotated)


def _is_init_cycle(cycle: list[str]) -> bool:
    """A package's __init__ and one of its own submodules importing each other.

    This is the cycle Flask's blueprint layout creates on purpose:
    ``myapp/blog/__init__.py`` defines ``bp`` and then imports ``views``,
    and ``views.py`` imports ``bp`` back from the package.
    """
    if len(cycle) != 2:
        return False
    first, second = cycle
    return second.startswith(f"{first}.") or first.startswith(f"{second}.")


def no_cycles(module_pattern: str | None = None, *, allow_init_cycles: bool = False) -> None:
    """Assert that no import cycles exist globally or inside a module pattern.

    With ``allow_init_cycles=True``, a cycle of exactly two modules, a
    package's ``__init__.py`` and one of its own submodules, is allowed.
    That is the cycle Flask's blueprint layout creates on purpose. Longer
    cycles through the same modules, such as a blueprint importing the
    app factory that registers it, are still reported.
    """
    graph = query_module._current_graph
    if graph is None:
        raise RuntimeError(
            "Archetype has not loaded a project yet.\n\n"
            "This usually means one of the following:\n"
            "  - You are calling imports() or module() outside of a @rule function\n"
            "  - You are running architecture.py directly with python architecture.py\n"
            "    instead of through archetype check or pytest\n\n"
            "To fix this, run your rules using one of these commands:\n"
            "  archetype check .\n"
            "  pytest\n\n"
            "If you need to load a project programmatically use:\n"
            "  from archetype import load_project\n"
            "  from pathlib import Path\n"
            "  load_project(Path(\".\"))"
        )

    if module_pattern is None:
        target_graph = graph
    else:
        matched_nodes = find_matching_nodes(module_pattern, list(graph.nodes))
        if not matched_nodes:
            query_module._record_unmatched_pattern(
                module_pattern,
                list(graph.nodes),
                role="Cycle",
            )
        target_graph = graph.subgraph(matched_nodes).copy()

    cycles = _checking_deadline(nx.simple_cycles(target_graph))
    if allow_init_cycles:
        cycles = (cycle for cycle in cycles if not _is_init_cycle(cycle))
    raw_cycles = list(islice(cycles, MAX_REPORTED_CYCLES + 1))
    if not raw_cycles:
        return
    if len(raw_cycles) > MAX_REPORTED_CYCLES:
        _raise_for_tangles(graph, target_graph, allow_init_cycles=allow_init_cycles)

    seen: set[tuple[str, ...]] = set()
    violations: list[Violation] = []

    for cycle in raw_cycles:
        check_deadline()
        normalized = _normalize_cycle(cycle)
        if normalized in seen:
            continue
        seen.add(normalized)
        violations.append(_cycle_violation(graph, list(normalized)))

    exc = ArchitectureViolation(f"Detected {len(violations)} circular import cycle(s).")
    setattr(exc, "violations", violations)
    raise exc


def _cycle_violation(graph: nx.DiGraph, cycle: list[str]) -> Violation:
    """One violation for a cycle, pointing at the import from its first module."""
    chain_nodes = cycle + [cycle[0]]
    violation_file, violation_line = query_module._edge_violation_location(
        graph,
        chain_nodes[0],
        chain_nodes[1],
    )
    return Violation(
        module=cycle[0],
        file=violation_file,
        line=violation_line,
        message=" imports ".join(chain_nodes),
        edge_files=query_module._path_edge_files(graph, chain_nodes),
        target=chain_nodes[1],
    )


def _shortest_cycle_through(tangle: nx.DiGraph, hub: str) -> list[str]:
    """The shortest cycle in tangle that passes through hub, starting at hub."""
    best: list[str] | None = None
    for successor in tangle.successors(hub):
        check_deadline()
        if successor == hub:
            return [hub]
        try:
            path = nx.shortest_path(tangle, source=successor, target=hub)
        except nx.NetworkXNoPath:
            continue
        if best is None or len(path) < len(best):
            best = path
    assert best is not None, "every module of a strongly connected group is on a cycle"
    return [hub] + best[:-1]


def _raise_for_tangles(
    graph: nx.DiGraph,
    target_graph: nx.DiGraph,
    *,
    allow_init_cycles: bool,
) -> None:
    """Report a graph with too many cycles to list, one group at a time.

    Listing the first cycles found would print hundreds of near-identical
    chains through the same few modules. Instead, each group of modules that
    import each other (a strongly connected component) is reported once: one
    short cycle through its most connected module, plus the modules that tie
    the group together, which are the ones worth untangling first.
    """
    tangles = [
        target_graph.subgraph(component).copy()
        for component in nx.strongly_connected_components(target_graph)
        if len(component) > 1
        and not (allow_init_cycles and len(component) == 2 and _is_init_cycle(sorted(component)))
    ]
    tangles.sort(key=lambda tangle: (-tangle.number_of_nodes(), min(tangle.nodes)))

    violations: list[Violation] = []
    context: list[str] = [
        f"More than {MAX_REPORTED_CYCLES} cycles: showing one short cycle for each "
        "group of modules that import each other, instead of listing them all."
    ]
    for tangle in tangles:
        check_deadline()
        ranked = sorted(tangle.nodes, key=lambda node: (-tangle.degree(node), node))
        violations.append(_cycle_violation(graph, _shortest_cycle_through(tangle, ranked[0])))
        context.append(
            f"{tangle.number_of_nodes()} modules import each other around {ranked[0]}. "
            f"Most connected: {', '.join(ranked[:5])}. Breaking imports to and from "
            "these usually removes most of the cycles."
        )

    exc = ArchitectureViolation(
        f"Detected more than {MAX_REPORTED_CYCLES} circular import cycles "
        f"in {len(tangles)} group(s) of modules."
    )
    setattr(exc, "violation_context", context)
    setattr(exc, "violations", violations)
    raise exc

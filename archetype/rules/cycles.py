"""Built-in rule for detecting circular imports in the project graph."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import islice
from pathlib import Path

import networkx as nx

import archetype.dsl.query as query_module
from archetype.analysis.deadline import check_deadline
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import find_matching_nodes

# The number of distinct cycles grows exponentially in a tangled graph (a
# 100-module package can have millions), so enumeration stops here instead of
# hanging. Projects below the cap get exactly the full list, as before.
MAX_REPORTED_CYCLES = 1000

# A suggestion that names hundreds of imports is not actionable, so the report
# names the first few and counts the rest.
MAX_NAMED_CUTS = 8

# How many modules of a group the report names before counting the rest.
MAX_NAMED_MODULES = 5

# The values no_cycles(report=...) accepts.
REPORT_GROUPS = "groups"
REPORT_CYCLES = "cycles"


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


def no_cycles(
    module_pattern: str | None = None,
    *,
    allow_init_cycles: bool = False,
    report: str = REPORT_GROUPS,
) -> None:
    """Assert that no import cycles exist globally or inside a module pattern.

    Each group of modules that import each other in a loop (a strongly
    connected component of the import graph) is reported as one violation,
    with one short cycle through it and one set of imports whose removal
    breaks every cycle in the group. Baselines recognise a group by the
    modules in it, so a group stays suppressed while its cycles change, and
    shows up as new when a module joins it.

    With ``report="cycles"``, every cycle is reported as its own violation
    instead, up to 1000 cycles. Above that, the report falls back to one
    violation per group.

    With ``allow_init_cycles=True``, a cycle of exactly two modules, a
    package's ``__init__.py`` and one of its own submodules, is allowed.
    That is the cycle Flask's blueprint layout creates on purpose. Longer
    cycles through the same modules, such as a blueprint importing the
    app factory that registers it, are still reported.
    """
    if report not in (REPORT_GROUPS, REPORT_CYCLES):
        raise ValueError(
            f"no_cycles(report=...) must be {REPORT_GROUPS!r} or {REPORT_CYCLES!r}, "
            f"not {report!r}."
        )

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

    if report == REPORT_GROUPS:
        groups = _cycle_groups(target_graph, allow_init_cycles)
        if groups:
            _raise_for_groups(
                graph,
                groups,
                allow_init_cycles=allow_init_cycles,
                message=f"Detected {len(groups)} group(s) of modules that import each other in a cycle.",
            )
        return

    cycles = _checking_deadline(nx.simple_cycles(target_graph))
    if allow_init_cycles:
        cycles = (cycle for cycle in cycles if not _is_init_cycle(cycle))
    raw_cycles = list(islice(cycles, MAX_REPORTED_CYCLES + 1))
    if not raw_cycles:
        return
    if len(raw_cycles) > MAX_REPORTED_CYCLES:
        groups = _cycle_groups(target_graph, allow_init_cycles)
        _raise_for_groups(
            graph,
            groups,
            allow_init_cycles=allow_init_cycles,
            message=(
                f"Detected more than {MAX_REPORTED_CYCLES} circular import cycles "
                f"in {len(groups)} group(s) of modules."
            ),
            heading=(
                f"More than {MAX_REPORTED_CYCLES} cycles: showing one short cycle for each "
                "group of modules that import each other, instead of listing them all."
            ),
        )

    seen: set[tuple[str, ...]] = set()
    violations: list[Violation] = []

    for cycle in raw_cycles:
        check_deadline()
        normalized = _normalize_cycle(cycle)
        if normalized in seen:
            continue
        seen.add(normalized)
        violations.append(_cycle_violation(graph, list(normalized)))

    context = [
        line
        for group in _cycle_groups(target_graph, allow_init_cycles)
        for line in _group_context(graph, group, allow_init_cycles)
    ]
    raise ArchitectureViolation(
        f"Detected {len(violations)} circular import cycle(s).",
        violations,
        context=context,
    )


def _has_reported_cycle(graph: nx.DiGraph, allow_init_cycles: bool) -> bool:
    """Whether graph has a cycle the rule reports.

    With allow_init_cycles, a cycle left after removing the imports of every
    allowed two-module cycle is a reported one. When none is left, a reported
    cycle can still run through those imports, such as a blueprint importing
    the app factory, so the cycles are listed. Those listed before the first
    reported one can only be allowed two-module cycles, each made of two
    imports of the graph, so the search stops after at most half as many
    cycles as imports.
    """
    if nx.is_directed_acyclic_graph(graph):
        return False
    if not allow_init_cycles:
        return True
    init_imports = [
        (source, target)
        for source, target in graph.edges
        if graph.has_edge(target, source) and _is_init_cycle([source, target])
    ]
    if not init_imports:
        return True
    if not nx.is_directed_acyclic_graph(nx.restricted_view(graph, [], init_imports)):
        return True
    for cycle in nx.simple_cycles(graph):
        check_deadline()
        if not _is_init_cycle(cycle):
            return True
    return False


def _cycle_groups(target_graph: nx.DiGraph, allow_init_cycles: bool) -> list[nx.DiGraph]:
    """Each group of modules that import each other with a reported cycle, largest first.

    A group is a strongly connected component of the graph. Every cycle lies
    inside one, so reporting them reports every cycle exactly once.
    """
    groups: list[nx.DiGraph] = []
    for component in nx.strongly_connected_components(target_graph):
        check_deadline()
        if len(component) == 1:
            (module,) = component
            if not target_graph.has_edge(module, module):
                continue
        group = target_graph.subgraph(component).copy()
        if allow_init_cycles and not _has_reported_cycle(group, allow_init_cycles=True):
            continue
        groups.append(group)
    groups.sort(key=lambda group: (-group.number_of_nodes(), min(group.nodes)))
    return groups


def _ranked(group: nx.DiGraph) -> list[str]:
    """The modules of a group, the ones with the most imports in and out of it first."""
    return sorted(group.nodes, key=lambda node: (-group.degree(node), node))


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


def _group_violation(graph: nx.DiGraph, group: nx.DiGraph, allow_init_cycles: bool) -> Violation:
    """One violation for a group: a short cycle through it, keyed by its modules.

    The cycle is only an example, and which one is shown can change with any
    import in the group. The fingerprint, the group's sorted modules, is what
    a baseline records, so the group stays suppressed while it keeps the same
    modules. Every file of the group counts for ``--changed-from``, since a
    change to any of them can add or remove one of its cycles.
    """
    violation = _cycle_violation(graph, _example_cycle(group, allow_init_cycles))
    files: list[Path] = []
    for source, target in sorted(group.edges):
        check_deadline()
        file_path, _ = query_module._edge_violation_location(graph, source, target)
        if file_path not in files:
            files.append(file_path)
    violation.edge_files = tuple(files)
    violation.fingerprint = ", ".join(sorted(group.nodes))
    return violation


def _example_cycle(group: nx.DiGraph, allow_init_cycles: bool) -> list[str]:
    """A short reported cycle of the group, through its most connected module that has one."""
    for hub in _ranked(group):
        cycle = _shortest_cycle_through(group, hub, allow_init_cycles=allow_init_cycles)
        if cycle is not None:
            return cycle
    raise AssertionError("every group the rule reports has a reported cycle")


def _shortest_cycle_through(
    tangle: nx.DiGraph,
    hub: str,
    *,
    allow_init_cycles: bool = False,
) -> list[str] | None:
    """The shortest reported cycle in tangle that passes through hub, starting at hub.

    An allowed two-module cycle is skipped by looking for the way back to hub
    without its closing import: the cycle found then has three modules or
    more, which is never an allowed one.
    """
    best: list[str] | None = None
    for successor in sorted(tangle.successors(hub)):
        check_deadline()
        if successor == hub:
            return [hub]
        # A read-only view of tangle, typed as the Graph that restricted_view returns.
        search: nx.Graph = tangle
        if allow_init_cycles and _is_init_cycle([hub, successor]) and tangle.has_edge(successor, hub):
            search = nx.restricted_view(tangle, [], [(successor, hub)])
        try:
            path = nx.shortest_path(search, source=successor, target=hub)
        except nx.NetworkXNoPath:
            continue
        if best is None or len(path) < len(best):
            best = path
    if best is None:
        return None
    return [hub] + best[:-1]


def _imports_to_cut(tangle: nx.DiGraph, allow_init_cycles: bool = False) -> list[tuple[str, str]]:
    """One set of imports whose removal breaks every reported cycle of the group.

    A smallest set is NP-hard to find, so the modules are ordered so that most
    imports point forward, from the ones imported most to the ones imported
    least, and the imports that point back are the ones to remove. Removing
    every backward import of an order cannot leave a cycle, because every
    remaining import moves forward through it. Each removal is then offered
    back, and an import the group can keep while the others are removed is
    dropped, so the set has nothing redundant in it.

    It is one way to break the cycles, not the only one, and not always the
    smallest: an import in it can often stay if others are removed instead.
    """
    order = sorted(
        tangle.nodes,
        key=lambda node: (-(tangle.in_degree(node) - tangle.out_degree(node)), node),
    )
    rank = {node: position for position, node in enumerate(order)}
    cuts = [
        (source, target)
        for source, target in sorted(tangle.edges)
        if rank[target] < rank[source] or source == target
    ]
    if not cuts:
        return []

    remaining = tangle.copy()
    remaining.remove_edges_from(cuts)
    for source, target in list(cuts):
        check_deadline()
        remaining.add_edge(source, target)
        if _has_reported_cycle(remaining, allow_init_cycles):
            remaining.remove_edge(source, target)
        else:
            cuts.remove((source, target))
    return cuts


def _display_path(path: Path) -> str:
    """The path as the report shows it, always with forward slashes.

    Relative to the project when the file is inside it, so the same failure
    reads the same in CI, on another machine and on Windows.
    """
    if str(path) == "<unknown>":
        return str(path)
    project_root = query_module._project_root
    if project_root is not None:
        try:
            return path.resolve().relative_to(Path(project_root).resolve()).as_posix()
        except (OSError, ValueError):
            pass
    return path.as_posix()


def _cut_summary(graph: nx.DiGraph, cuts: list[tuple[str, str]]) -> str:
    """A line naming the imports to remove, with the file and line that carry each."""
    named = []
    for source, target in cuts[:MAX_NAMED_CUTS]:
        check_deadline()
        violation_file, violation_line = query_module._edge_violation_location(graph, source, target)
        named.append(f"{_display_path(violation_file)}:{violation_line} ({source} imports {target})")
    what = "this import" if len(cuts) == 1 else f"these {len(cuts)} imports"
    summary = f"One way to break every cycle in this group is to remove {what}: " + "; ".join(named)
    if len(cuts) > MAX_NAMED_CUTS:
        summary += f"; and {len(cuts) - MAX_NAMED_CUTS} more"
    return summary + "."


def _group_summary(group: nx.DiGraph) -> str:
    """A line naming the modules of a group."""
    size = group.number_of_nodes()
    if size == 1:
        return f"{next(iter(group.nodes))} imports itself."
    if size <= MAX_NAMED_MODULES:
        return f"{size} modules import each other: {', '.join(sorted(group.nodes))}."
    named = ", ".join(_ranked(group)[:MAX_NAMED_MODULES])
    return (
        f"{size} modules import each other, most connected first: "
        f"{named} and {size - MAX_NAMED_MODULES} more."
    )


def _group_context(graph: nx.DiGraph, group: nx.DiGraph, allow_init_cycles: bool) -> list[str]:
    """The lines that describe a group: its modules, then the imports to remove."""
    check_deadline()
    lines = [_group_summary(group)]
    cuts = _imports_to_cut(group, allow_init_cycles)
    if cuts:
        lines.append(_cut_summary(graph, cuts))
    return lines


def _raise_for_groups(
    graph: nx.DiGraph,
    groups: list[nx.DiGraph],
    *,
    allow_init_cycles: bool,
    message: str,
    heading: str | None = None,
) -> None:
    """Report one violation per group of modules that import each other."""
    violations: list[Violation] = []
    context: list[str] = [] if heading is None else [heading]
    for group in groups:
        check_deadline()
        violations.append(_group_violation(graph, group, allow_init_cycles))
        context.extend(_group_context(graph, group, allow_init_cycles))
    raise ArchitectureViolation(message, violations, context=context)

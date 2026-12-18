"""Built-in rule for keeping sibling packages from importing one another."""

from __future__ import annotations

from collections.abc import Iterable

import archetype.dsl.query as query_module
from archetype.analysis.allow import Allow, Allowances
from archetype.analysis.deadline import check_deadline
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import find_matching_nodes, validate_pattern


def independent(
    module_patterns: list[str],
    *,
    indirect: bool = False,
    allow: Iterable[Allow] | None = None,
) -> None:
    """Assert that no module in one pattern imports a module in another.

    Typical use is a set of feature packages that should only meet through
    shared lower layers, never by importing each other directly:

        independent(["myapp.billing", "myapp.orders", "myapp.shipping"])

    Imports within a single pattern are allowed. If patterns overlap, a
    module belongs to the first pattern it matches.

    By default only direct imports are checked. With ``indirect=True``, a
    package also must not reach another through modules outside all the
    patterns, such as ``billing -> shared.utils -> orders``. Each such chain
    is reported once, at its first import.

    ``allow`` lists imports to permit anyway, each with a reason. With
    ``indirect=True``, an allowed import is also left out of the chain
    search.
    """
    allowances = Allowances(allow, method="independent")
    graph = query_module._current_graph
    if graph is None:
        raise RuntimeError(query_module._not_loaded_project_message())
    if len(module_patterns) < 2:
        raise ValueError("independent() needs at least two module patterns.")
    for pattern in module_patterns:
        validate_pattern(pattern)

    all_nodes = list(graph.nodes)
    node_owner: dict[str, str] = {}
    for pattern in module_patterns:
        matched = find_matching_nodes(pattern, all_nodes)
        if not matched:
            query_module._record_unmatched_pattern(pattern, all_nodes, role="Independent")
        for node in matched:
            node_owner.setdefault(node, pattern)

    violations: list[Violation] = []
    for source, target in graph.edges:
        check_deadline()
        source_owner = node_owner.get(source)
        target_owner = node_owner.get(target)
        if source_owner is None or target_owner is None or source_owner == target_owner:
            continue
        for violation_file, violation_line in query_module._edge_violation_locations(
            graph, source, target
        ):
            violations.append(
                Violation(
                    module=source,
                    file=violation_file,
                    line=violation_line,
                    message=(
                        f"Independence violation: '{source}' in '{source_owner}' imports "
                        f"'{target}' in '{target_owner}'."
                    ),
                    target=target,
                )
            )

    violations = allowances.split(violations)

    if indirect:
        declared = set(node_owner)
        # One expanded copy for the whole rule: rebuilding it per source module
        # is quadratic, and the chain search only reads it.
        dependencies = query_module._dependency_graph(allowances.without_allowed(graph))
        if allowances:
            allowances.note_chain_imports(
                graph,
                query_module._dependency_graph(graph),
                sources=declared,
                targets=declared,
            )
        for source in sorted(declared):
            check_deadline()
            owner = node_owner[source]
            for path in query_module._indirect_paths(
                dependencies,
                source,
                declared=declared,
                is_target=lambda node, own=owner: node_owner.get(node, own) != own,
            ):
                violations.append(query_module._indirect_violation(dependencies, path))

    allowances.report_stale()
    if violations:
        exc = ArchitectureViolation(
            f"Independent modules import each other in {len(violations)} place(s)."
        )
        setattr(exc, "violations", violations)
        raise exc

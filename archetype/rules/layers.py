"""Built-in layering rule for enforcing top-down architectural dependencies."""

from __future__ import annotations

from collections.abc import Iterable

import archetype.dsl.query as query_module
from archetype.analysis.allow import Allow, Allowances
from archetype.analysis.deadline import check_deadline
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import find_matching_nodes


class LayerOrderRule:
    """Rule object that validates import directions across declared layers."""

    def __init__(self, layer_patterns: list[str]) -> None:
        self.layer_patterns = layer_patterns

    def _require_graph(self):
        graph = query_module._current_graph
        if graph is None:
            raise RuntimeError(query_module._not_loaded_project_message())
        return graph

    def are_ordered(
        self, *, indirect: bool = False, allow: Iterable[Allow] | None = None
    ) -> None:
        """Assert that lower layers do not import upper layers.

        By default only direct imports are checked. With ``indirect=True``,
        a lower layer also must not reach an upper layer through modules
        that belong to no layer, such as ``low -> utils -> high``. Each such
        chain is reported once, at its first import.

        ``allow`` lists imports to permit anyway, each with a reason. With
        ``indirect=True``, an allowed import is also left out of the chain
        search.
        """
        allowances = Allowances(allow, method="are_ordered")
        graph = self._require_graph()

        violations: list[Violation] = []
        all_nodes = list(graph.nodes)
        for upper_index, upper_pattern in enumerate(self.layer_patterns):
            for lower_pattern in self.layer_patterns[upper_index + 1 :]:
                lower_nodes = find_matching_nodes(lower_pattern, all_nodes)
                upper_nodes = set(find_matching_nodes(upper_pattern, all_nodes))
                if not lower_nodes:
                    query_module._record_unmatched_pattern(
                        lower_pattern,
                        all_nodes,
                        role="Layer",
                    )
                if not upper_nodes:
                    query_module._record_unmatched_pattern(
                        upper_pattern,
                        all_nodes,
                        role="Layer",
                    )

                for source in lower_nodes:
                    check_deadline()
                    for target in graph.successors(source):
                        if target not in upper_nodes:
                            continue
                        message = (
                            f"Layering violation (upward dependency): lower layer "
                            f"'{lower_pattern}' module '{source}' imports upper layer "
                            f"'{upper_pattern}' module '{target}'."
                        )
                        for violation_file, violation_line in (
                            query_module._edge_violation_locations(graph, source, target)
                        ):
                            violations.append(
                                Violation(
                                    module=source,
                                    file=violation_file,
                                    line=violation_line,
                                    message=message,
                                    target=target,
                                )
                            )

        violations = allowances.split(violations)
        if indirect:
            violations.extend(self._indirect_upward_chains(graph, allowances))

        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Layer ordering violated by {len(violations)} upward import(s)."
            )
            setattr(exc, "violations", violations)
            raise exc

    def _indirect_upward_chains(self, graph, allowances: Allowances) -> list[Violation]:
        all_nodes = list(graph.nodes)
        node_layer_index: dict[str, int] = {}
        for index, pattern in enumerate(self.layer_patterns):
            for node in find_matching_nodes(pattern, all_nodes):
                node_layer_index.setdefault(node, index)

        declared = set(node_layer_index)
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
        violations: list[Violation] = []
        for source in sorted(declared):
            check_deadline()
            source_index = node_layer_index[source]
            for path in query_module._indirect_paths(
                dependencies,
                source,
                declared=declared,
                is_target=lambda node, limit=source_index: node_layer_index.get(node, limit)
                < limit,
            ):
                violations.append(query_module._indirect_violation(dependencies, path))
        return violations

    def are_adjacent(self, *, allow: Iterable[Allow] | None = None) -> None:
        """Assert that cross-layer imports only reach the immediately next
        layer -- no upward imports, and no skipping over a layer.

        `are_ordered()` allows a top layer to reach straight past a middle
        layer into the bottom one; `are_adjacent()` additionally requires
        every cross-layer import to route through the layer directly below
        it, which is what "layered architecture" usually means in review.
        It is a strict superset of `are_ordered()` -- call one or the
        other, not both, to avoid the same edge being reported twice.

        ``allow`` lists imports to permit anyway, each with a reason.
        """
        allowances = Allowances(allow, method="are_adjacent")
        graph = self._require_graph()
        all_nodes = list(graph.nodes)

        layer_node_sets: list[set[str]] = []
        for pattern in self.layer_patterns:
            nodes = set(find_matching_nodes(pattern, all_nodes))
            if not nodes:
                query_module._record_unmatched_pattern(pattern, all_nodes, role="Layer")
            layer_node_sets.append(nodes)

        # A node's layer index is the first pattern it matches. Layers are
        # expected not to overlap; if they do, the earliest-listed layer
        # wins, matching how are_ordered() treats each pair independently.
        node_layer_index: dict[str, int] = {}
        for index, nodes in enumerate(layer_node_sets):
            for node in nodes:
                node_layer_index.setdefault(node, index)

        violations: list[Violation] = []
        for source, target in graph.edges:
            check_deadline()
            source_index = node_layer_index.get(source)
            target_index = node_layer_index.get(target)
            if source_index is None or target_index is None:
                continue  # not part of the declared layering
            distance = target_index - source_index
            if distance in (0, 1):
                continue  # same layer, or the adjacent layer below: fine

            source_layer = self.layer_patterns[source_index]
            target_layer = self.layer_patterns[target_index]
            if distance < 0:
                message = (
                    f"Layering violation (upward dependency): '{source}' in layer "
                    f"'{source_layer}' imports '{target}' in layer '{target_layer}'."
                )
            else:
                skipped = self.layer_patterns[source_index + 1 : target_index]
                message = (
                    f"Layering violation (skipped layer): '{source}' in layer "
                    f"'{source_layer}' imports '{target}' in layer '{target_layer}', "
                    f"skipping {skipped!r}. Imports must route through the adjacent "
                    f"layer."
                )
            for violation_file, violation_line in query_module._edge_violation_locations(
                graph, source, target
            ):
                violations.append(
                    Violation(
                        module=source,
                        file=violation_file,
                        line=violation_line,
                        message=message,
                        target=target,
                    )
                )

        violations = allowances.split(violations)
        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Layer adjacency violated by {len(violations)} import(s)."
            )
            setattr(exc, "violations", violations)
            raise exc


def layers(layer_patterns: list[str]) -> LayerOrderRule:
    """Create a layer-order rule for modules listed top-to-bottom."""
    return LayerOrderRule(layer_patterns)

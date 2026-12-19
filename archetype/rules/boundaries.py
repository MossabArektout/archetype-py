"""Built-in module boundary rule for protecting internal module access."""

from __future__ import annotations

from collections.abc import Iterable

import archetype.dsl.query as query_module
from archetype.analysis.allow import Allow, Allowances
from archetype.analysis.deadline import check_deadline
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import find_matching_nodes, validate_pattern


class ModuleBoundaryRule:
    """Rule object for enforcing module import boundaries."""

    def __init__(self, protected_pattern: str) -> None:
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
        self.graph = graph
        self.protected_pattern = protected_pattern

    def only_imported_within(
        self,
        parent_pattern: str,
        *more_parent_patterns: str,
        allow: Iterable[Allow] | None = None,
    ) -> None:
        """Assert protected modules are imported only from inside the parent patterns.

        Pass more than one pattern to allow several importers:
        ``only_imported_within("myapp.api", "myapp.workers")`` lets modules in
        either package import the protected one.

        ``allow`` lists outside imports to permit anyway, each with a reason.
        """
        allowances = Allowances(allow, method="only_imported_within")
        violations: list[Violation] = []
        all_nodes = list(self.graph.nodes)
        parent_patterns = (parent_pattern, *more_parent_patterns)
        parent_nodes: set[str] = set()
        for pattern in parent_patterns:
            matched = find_matching_nodes(pattern, all_nodes)
            if not matched:
                query_module._record_unmatched_pattern(pattern, all_nodes, role="Parent")
            parent_nodes.update(matched)
        protected_nodes = set(find_matching_nodes(self.protected_pattern, all_nodes))
        if not protected_nodes:
            query_module._record_unmatched_pattern(
                self.protected_pattern,
                all_nodes,
                role="Protected",
            )

        # A protected package importing its own submodules is not an import
        # from outside it, even when the allowed parent does not contain it.
        # Group protected modules by their top-most protected ancestor, so a
        # pattern such as "myapp.**.internal" still keeps two different
        # internal packages apart.
        protected_root = _protected_roots(protected_nodes)
        allowed_within = " or ".join(f"'{pattern}'" for pattern in parent_patterns)

        for source, target in self.graph.edges:
            check_deadline()
            source_in_parent = source in parent_nodes
            target_is_protected = target in protected_nodes
            same_protected_package = (
                target_is_protected
                and source in protected_root
                and protected_root[source] == protected_root[target]
            )
            if not source_in_parent and target_is_protected and not same_protected_package:
                for violation_file, violation_line in query_module._edge_violation_locations(
                    self.graph, source, target
                ):
                    violations.append(
                        Violation(
                            module=source,
                            file=violation_file,
                            line=violation_line,
                            message=(
                                f"Boundary violation: outside module '{source}' imports "
                                f"protected module '{target}' (allowed only within "
                                f"{allowed_within})."
                            ),
                            target=target,
                        )
                    )

        violations = allowances.split(violations)
        allowances.report_stale()
        if violations:
            exc = ArchitectureViolation(
                f"Module boundary violated by {len(violations)} import(s) into '{self.protected_pattern}'."
            )
            setattr(exc, "violations", violations)
            raise exc


def _protected_roots(protected_nodes: set[str]) -> dict[str, str]:
    """Map each protected module to its top-most protected ancestor (or itself)."""
    roots: dict[str, str] = {}
    for node in protected_nodes:
        parts = node.split(".")
        root = node
        for end in range(1, len(parts)):
            ancestor = ".".join(parts[:end])
            if ancestor in protected_nodes:
                root = ancestor
                break
        roots[node] = root
    return roots


def module(protected_pattern: str) -> ModuleBoundaryRule:
    """Create a module boundary rule for a protected module pattern."""
    validate_pattern(protected_pattern)
    return ModuleBoundaryRule(protected_pattern)

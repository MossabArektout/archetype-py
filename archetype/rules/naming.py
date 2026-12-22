"""Built-in naming convention rules based on static AST inspection."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import archetype.dsl.query as query_module
from archetype.analysis.ast_utils import (
    get_class_names,
    get_top_level_function_names,
    read_source,
)
from archetype.analysis.deadline import check_deadline
from archetype.analysis.imports import (
    MODULE_FILES_KEY,
    module_files,
    resolve_module_file,
)
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import find_matching_nodes


def _matched_python_files(module_pattern: str) -> list[Path]:
    root = query_module._current_root
    graph = query_module._current_graph
    if root is None or graph is None:
        raise RuntimeError(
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

    graph_nodes = list(graph.nodes)
    matched_modules = set(find_matching_nodes(module_pattern, graph_nodes))
    if not matched_modules:
        query_module._record_unmatched_pattern(module_pattern, graph_nodes, role="Naming")
    # Read the files the graph was built from, so every layout it supports is
    # covered. A graph built by hand may not record them; look those up.
    if any(MODULE_FILES_KEY in data for _, data in graph.nodes(data=True)):
        return sorted({file for name in matched_modules for file in module_files(graph, name)})
    search_root = query_module._project_root or root
    located = (resolve_module_file(name, search_root) for name in matched_modules)
    return sorted({file for file in located if file is not None})


class ClassesInQuery:
    """Naming query for class definitions in matched modules."""

    def __init__(self, module_pattern: str) -> None:
        self.module_pattern = module_pattern
        self.files = _matched_python_files(module_pattern)

    def all_match(self, name_pattern: str) -> None:
        """Assert all class names in matched files satisfy a regex."""
        violations: list[Violation] = []
        regex = re.compile(name_pattern)

        for file_path in self.files:
            check_deadline()
            tree = ast.parse(read_source(file_path), filename=str(file_path))
            for class_name in get_class_names(tree):
                if not regex.fullmatch(class_name):
                    violations.append(
                        Violation(
                            module=self.module_pattern,
                            file=file_path,
                            line=0,
                            message=(
                                f"Class '{class_name}' does not match required pattern "
                                f"'{name_pattern}'."
                            ),
                        )
                    )

        if violations:
            exc = ArchitectureViolation(
                f"Naming rule failed: {len(violations)} class name violation(s)."
            )
            setattr(exc, "violations", violations)
            raise exc


class FunctionsInQuery:
    """Naming query for required module-level function presence."""

    def __init__(self, module_pattern: str) -> None:
        self.module_pattern = module_pattern
        self.files = _matched_python_files(module_pattern)

    def must_include(self, function_name: str) -> None:
        """Assert each matched file defines the required top-level function."""
        violations: list[Violation] = []

        for file_path in self.files:
            check_deadline()
            tree = ast.parse(read_source(file_path), filename=str(file_path))
            top_level_functions = get_top_level_function_names(tree)
            if function_name not in top_level_functions:
                violations.append(
                    Violation(
                        module=self.module_pattern,
                        file=file_path,
                        line=0,
                        message=(
                            f"Missing required top-level function '{function_name}'."
                        ),
                    )
                )

        if violations:
            exc = ArchitectureViolation(
                f"Naming rule failed: required function '{function_name}' missing in "
                f"{len(violations)} file(s)."
            )
            setattr(exc, "violations", violations)
            raise exc


def classes_in(module_pattern: str) -> ClassesInQuery:
    """Create a class-naming query for modules matching module_pattern."""
    return ClassesInQuery(module_pattern)


def functions_in(module_pattern: str) -> FunctionsInQuery:
    """Create a function-presence query for modules matching module_pattern."""
    return FunctionsInQuery(module_pattern)

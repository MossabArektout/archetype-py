"""Manual performance benchmark runner for archetype-py."""

from __future__ import annotations

import ast
import platform
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from archetype.analysis.imports import build_import_graph
from archetype.dsl import query as query_module
from archetype.dsl.query import _current_graph, imports, load_project
from archetype.rule import registry, rule
from archetype.rules import layers, no_cycles

from benchmarks.fixtures import generate_layered_project


@dataclass(slots=True)
class BenchmarkResult:
    name: str
    file_count: int
    node_count: int
    edge_count: int
    parse_time_ms: float
    graph_build_time_ms: float
    rule_execution_time_ms: float
    total_time_ms: float


def _parse_all(python_files: list[Path]) -> None:
    for file_path in python_files:
        ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))


def _best_ms(action: Callable[[], object], repeats: int) -> float:
    """The fastest of ``repeats`` runs, the one least disturbed by other processes."""
    best = float("inf")
    for _ in range(repeats):
        start = time.perf_counter()
        action()
        best = min(best, time.perf_counter() - start)
    return best * 1000.0


def run_single_benchmark(
    benchmark_name: str, scale_factor: int, *, repeats: int = 3
) -> BenchmarkResult:
    """Run one benchmark scenario and return collected timings and graph stats."""
    with tempfile.TemporaryDirectory(prefix="archetype-bench-") as temp_dir:
        root = Path(temp_dir)
        package_dir = generate_layered_project(root, scale_factor=scale_factor)

        python_files = sorted(root.rglob("*.py"))
        file_count = len(python_files)

        # Read everything once first: the first read of a new file is slower,
        # and would otherwise count only against the parse time.
        for file_path in python_files:
            file_path.read_bytes()

        parse_time_ms = _best_ms(lambda: _parse_all(python_files), repeats)
        graph_build_time_ms = _best_ms(lambda: build_import_graph(root), repeats)

        load_project(root)
        layer_paths = [
            f"{package_dir.name}.api",
            f"{package_dir.name}.services",
            f"{package_dir.name}.db",
        ]

        registry.clear()

        @rule(f"{benchmark_name}-no-cycles")
        def _no_cycles() -> None:
            no_cycles(package_dir.name)

        @rule(f"{benchmark_name}-layers")
        def _layers() -> None:
            layers(layer_paths).are_ordered()

        @rule(f"{benchmark_name}-api-must-not-import-db")
        def _must_not_import() -> None:
            imports(f"{package_dir.name}.api").must_not_import(f"{package_dir.name}.db")

        rules_start = time.perf_counter()
        registry.run_all()
        rules_end = time.perf_counter()

        # Imported for benchmarking internals; query module holds the live runtime value.
        runtime_graph = query_module._current_graph if query_module._current_graph is not None else _current_graph
        assert runtime_graph is not None

        rule_execution_time_ms = (rules_end - rules_start) * 1000.0
        total_time_ms = (
            parse_time_ms + graph_build_time_ms + rule_execution_time_ms
        )

        result = BenchmarkResult(
            name=benchmark_name,
            file_count=file_count,
            node_count=runtime_graph.number_of_nodes(),
            edge_count=runtime_graph.number_of_edges(),
            parse_time_ms=parse_time_ms,
            graph_build_time_ms=graph_build_time_ms,
            rule_execution_time_ms=rule_execution_time_ms,
            total_time_ms=total_time_ms,
        )

        registry.clear()
        return result


def format_benchmark_table(results: list[BenchmarkResult]) -> str:
    """Format benchmark results into a markdown table."""
    headers = ["name", "files", "nodes", "edges", "parse ms", "graph ms", "graph / parse", "rules ms", "total ms"]
    rows = [
        [
            result.name,
            str(result.file_count),
            str(result.node_count),
            str(result.edge_count),
            f"{result.parse_time_ms:.2f}",
            f"{result.graph_build_time_ms:.2f}",
            f"{result.graph_build_time_ms / result.parse_time_ms:.2f}",
            f"{result.rule_execution_time_ms:.2f}",
            f"{result.total_time_ms:.2f}",
        ]
        for result in results
    ]

    table_lines = [
        "| " + " | ".join(headers) + " |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        table_lines.append("| " + " | ".join(row) + " |")
    return "\n".join(table_lines)


def write_benchmarks_md(results: list[BenchmarkResult]) -> None:
    """Write BENCHMARKS.md at project root with benchmark output and metadata."""
    repo_root = Path(__file__).resolve().parent.parent
    table = format_benchmark_table(results)

    content = "\n".join(
        [
            "# Benchmarks",
            "",
            "This document tracks `archetype check` performance across synthetic Python codebases of increasing size.",
            "Run benchmarks manually with:",
            "",
            "```bash",
            "python benchmarks/run_benchmarks.py",
            "```",
            "",
            "## Results",
            "",
            table,
            "",
            "## Timing Columns",
            "",
            "- `parse ms`: Time to parse all Python files with `ast.parse`.",
            "- `graph ms`: Time to build the import graph with `build_import_graph`.",
            "- `graph / parse`: How many times longer the graph takes than parsing alone. "
            "The target is at most 1.5 at scale-10.",
            "- `rules ms`: Time to execute `no_cycles`, `layers`, and `must_not_import` rules.",
            "- `total ms`: Sum of parse, graph, and rules timing.",
            "",
            "## Notes",
            "",
            "- `parse ms` and `graph ms` are the fastest of three runs "
            "(a single run for scale-100), after every file has been read once.",
            "- These numbers measure a **cold** run: `graph ms` calls "
            "`build_import_graph` directly, bypassing the import graph cache "
            "(see `archetype check --no-cache`). A real `archetype check` run "
            "on an unchanged project reuses the cached graph and is "
            "substantially faster than the `graph ms` figure above suggests; "
            "these results represent the worst case (first run, or after any "
            "file changes).",
            "- Numbers vary run-to-run (background load, disk I/O for the "
            "synthetic project's temp files) by roughly 10-15% at this scale; "
            "treat this as an order-of-magnitude reference, not a precise "
            "regression baseline. Exact regression tracking is handled "
            "separately by `pytest -m benchmark` "
            "(`benchmarks/test_performance_regression.py`).",
            "",
            "## Runtime Metadata",
            "",
            f"- Python: `{sys.version}`",
            f"- Platform: `{platform.platform()}`",
        ]
    )

    (repo_root / "BENCHMARKS.md").write_text(content + "\n", encoding="utf-8")


if __name__ == "__main__":
    scenarios = [
        ("scale-1", 1, 3),
        ("scale-2", 2, 3),
        ("scale-4", 4, 3),
        ("scale-10", 10, 3),
        ("scale-100", 100, 1),
    ]

    benchmark_results: list[BenchmarkResult] = []
    for benchmark_name, scale, repeats in scenarios:
        print(f"Running benchmark '{benchmark_name}' (scale={scale})...")
        benchmark_results.append(run_single_benchmark(benchmark_name, scale, repeats=repeats))

    table = format_benchmark_table(benchmark_results)
    print("\n" + table)
    write_benchmarks_md(benchmark_results)

"""Opt-in benchmark regression tests (run with `pytest -m benchmark`)."""

from __future__ import annotations

import ast
import time

import pytest

from archetype.analysis.imports import build_import_graph
from archetype.dsl.query import imports, load_project
from archetype.rule import registry, rule
from archetype.rules import layers, no_cycles

from benchmarks.fixtures import generate_layered_project


@pytest.mark.benchmark
def test_build_import_graph_scale_1_under_2_seconds(tmp_path) -> None:
    generate_layered_project(tmp_path, scale_factor=1)

    start = time.perf_counter()
    build_import_graph(tmp_path)
    elapsed = time.perf_counter() - start

    assert elapsed < 2.0


@pytest.mark.benchmark
def test_build_import_graph_scale_2_under_5_seconds(tmp_path) -> None:
    generate_layered_project(tmp_path, scale_factor=2)

    start = time.perf_counter()
    build_import_graph(tmp_path)
    elapsed = time.perf_counter() - start

    assert elapsed < 5.0


@pytest.mark.benchmark
def test_build_import_graph_scale_10_within_1_5x_parse_time(tmp_path) -> None:
    generate_layered_project(tmp_path, scale_factor=10)
    python_files = sorted(tmp_path.rglob("*.py"))
    for file_path in python_files:
        file_path.read_bytes()

    # The two are timed in turn and the fastest of each is compared, so a busy
    # moment on the machine does not count against only one of them.
    parse_times: list[float] = []
    graph_times: list[float] = []
    for _ in range(7):
        start = time.perf_counter()
        for file_path in python_files:
            ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        parse_times.append(time.perf_counter() - start)

        start = time.perf_counter()
        build_import_graph(tmp_path)
        graph_times.append(time.perf_counter() - start)

    assert min(graph_times) <= 1.5 * min(parse_times)


@pytest.mark.benchmark
def test_build_import_graph_10k_modules_under_20_seconds(tmp_path) -> None:
    generate_layered_project(tmp_path, scale_factor=100)

    start = time.perf_counter()
    graph = build_import_graph(tmp_path)
    elapsed = time.perf_counter() - start

    assert graph.number_of_nodes() > 10_000
    assert elapsed < 20.0


@pytest.mark.benchmark
def test_three_rules_scale_1_under_1_second(tmp_path) -> None:
    package_dir = generate_layered_project(tmp_path, scale_factor=1)
    load_project(tmp_path)

    registry.clear()

    layer_paths = [
        f"{package_dir.name}.api",
        f"{package_dir.name}.services",
        f"{package_dir.name}.db",
    ]

    @rule("benchmark-test-no-cycles")
    def _no_cycles() -> None:
        no_cycles(package_dir.name)

    @rule("benchmark-test-layers")
    def _layers() -> None:
        layers(layer_paths).are_ordered()

    @rule("benchmark-test-must-not-import")
    def _must_not_import() -> None:
        imports(f"{package_dir.name}.api").must_not_import(f"{package_dir.name}.db")

    start = time.perf_counter()
    registry.run_all()
    elapsed = time.perf_counter() - start

    registry.clear()

    assert elapsed < 1.0

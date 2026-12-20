"""An interrupted write must keep the old baseline or cache, never half of one."""

from __future__ import annotations

import os
from pathlib import Path

import networkx as nx
import pytest

from archetype.analysis import files
from archetype.analysis.cache import (
    get_cache_path,
    load_cached_graph,
    save_cached_graph,
)
from archetype.analysis.files import write_atomically
from archetype.baseline import load_baseline, write_baseline


def _interrupt_the_final_step(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(files.os, "replace", interrupted)


def test_interrupted_baseline_write_keeps_the_old_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: the baseline was written in place, so Ctrl+C left it truncated."""
    path = tmp_path / "baseline.json"
    write_baseline(path, {"version": 1, "violations": []})
    old = path.read_bytes()

    _interrupt_the_final_step(monkeypatch)
    big = [{"rule": "r", "module": f"m{i}", "file": "f.py", "line": i, "message": "x"} for i in range(500)]
    with pytest.raises(KeyboardInterrupt):
        write_baseline(path, {"version": 1, "violations": big})

    assert path.read_bytes() == old
    assert load_baseline(path) is not None
    assert sorted(p.name for p in tmp_path.iterdir()) == ["baseline.json"]


def test_interrupted_cache_write_keeps_the_old_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph = nx.DiGraph()
    graph.add_edge("a", "b")
    save_cached_graph(tmp_path, graph, {"sig": 1.0})
    cache_path = get_cache_path(tmp_path)
    old = cache_path.read_bytes()

    _interrupt_the_final_step(monkeypatch)
    bigger = nx.DiGraph()
    bigger.add_edges_from((f"m{i}", f"m{i + 1}") for i in range(500))
    with pytest.raises(KeyboardInterrupt):
        save_cached_graph(tmp_path, bigger, {"sig": 2.0})

    assert cache_path.read_bytes() == old
    loaded, signatures = load_cached_graph(tmp_path)
    assert loaded is not None and list(loaded.edges) == [("a", "b")]
    assert signatures == {"sig": 1.0}
    assert not [p for p in cache_path.parent.iterdir() if p.suffix == ".tmp"]


def test_write_atomically_writes_text_like_write_text(tmp_path: Path) -> None:
    text = "line one\nlíne two\n"
    expected = tmp_path / "expected.txt"
    expected.write_text(text, encoding="utf-8")

    write_atomically(tmp_path / "actual.txt", text)

    assert (tmp_path / "actual.txt").read_bytes() == expected.read_bytes()


def test_write_atomically_replaces_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"old contents that are longer")

    write_atomically(path, b"new")

    assert path.read_bytes() == b"new"
    assert os.listdir(tmp_path) == ["data.bin"]

"""Timed-out rules stop instead of running on in the background (#139)."""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import archetype.dsl.query as query_module
from archetype.analysis.deadline import RuleTimeout, check_deadline, set_deadline
from archetype.dsl.query import imports, load_project
from archetype.rule import registry, rule
from archetype.rules import no_cycles


@pytest.fixture(autouse=True)
def clean_state() -> None:
    registry.clear()
    query_module._current_graph = None
    query_module._project_root = None
    yield
    registry.clear()
    query_module._current_graph = None
    query_module._project_root = None


def _past_deadline(call: Callable[[], None]) -> None:
    """Run ``call`` in a fresh context whose deadline has already passed."""

    def run() -> None:
        set_deadline(0)
        call()

    contextvars.copy_context().run(run)


def _tangle(tmp_path: Path) -> Path:
    names = [f"m{index}" for index in range(6)]
    for name in names:
        path = tmp_path / "tangle" / f"{name}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "".join(f"from tangle import {other}\n" for other in names if other != name),
            encoding="utf-8",
        )
    (tmp_path / "tangle" / "__init__.py").write_text("", encoding="utf-8")
    return tmp_path


def test_check_deadline_does_nothing_without_a_deadline() -> None:
    check_deadline()


def test_check_deadline_raises_once_the_deadline_has_passed() -> None:
    with pytest.raises(RuleTimeout):
        _past_deadline(check_deadline)


def test_import_queries_stop_at_a_passed_deadline() -> None:
    load_project(Path(__file__).parent / "fixtures" / "simple_project", no_cache=True)

    with pytest.raises(RuleTimeout):
        _past_deadline(
            lambda: imports("simple_project.*").must_not_depend_on("simple_project.db")
        )


def test_no_cycles_stops_at_a_passed_deadline(tmp_path: Path) -> None:
    load_project(_tangle(tmp_path), no_cache=True)

    with pytest.raises(RuleTimeout):
        _past_deadline(lambda: no_cycles("tangle"))


def test_timed_out_rule_thread_stops_at_the_next_deadline_check() -> None:
    stopped = threading.Event()

    @rule("slow-traversal", timeout=0.05)
    def slow_traversal() -> None:
        try:
            while True:
                check_deadline()
                time.sleep(0.005)
        finally:
            stopped.set()

    results = registry.run_all()

    assert results[0].timed_out is True
    assert results[0].passed is False
    assert stopped.wait(2), "the timed-out rule kept running in the background"


def test_a_rule_catching_exception_cannot_swallow_the_timeout() -> None:
    stopped = threading.Event()

    @rule("swallows-errors", timeout=0.05)
    def swallows_errors() -> None:
        try:
            while True:
                try:
                    check_deadline()
                except Exception:  # noqa: BLE001 - the point of the test
                    pass
                time.sleep(0.005)
        finally:
            stopped.set()

    results = registry.run_all()

    assert results[0].timed_out is True
    assert stopped.wait(2)


def test_the_deadline_stays_inside_the_rule_thread() -> None:
    @rule("slow-rule", timeout=0.01)
    def slow_rule() -> None:
        time.sleep(0.1)

    @rule("no-timeout")
    def no_timeout() -> None:
        time.sleep(0.02)
        check_deadline()

    results = {result.name: result for result in registry.run_all()}

    assert results["slow-rule"].timed_out is True
    assert results["no-timeout"].passed is True
    check_deadline()

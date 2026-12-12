"""Tests for the built-in independent() rule."""

from __future__ import annotations

from pathlib import Path

import pytest

import archetype.dsl.query as query_module
from archetype.dsl.query import load_project
from archetype.rules import independent


def _features(write_modules, root: Path, *, billing_source: str) -> None:
    write_modules(
        root,
        {
            "myapp.billing.invoice": billing_source,
            "myapp.orders.order": "",
            "myapp.shared.helpers": "from myapp.orders import order\n",
        },
    )


def test_independent_reports_direct_imports(write_modules, tmp_path: Path) -> None:
    _features(write_modules, tmp_path, billing_source="from myapp.orders import order\n")
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        independent(["myapp.billing", "myapp.orders"])

    violation = error.value.violations[0]
    assert (violation.module, violation.target) == ("myapp.billing.invoice", "myapp.orders.order")


def test_independent_ignores_indirect_chains_by_default(write_modules, tmp_path: Path) -> None:
    _features(write_modules, tmp_path, billing_source="from myapp.shared import helpers\n")
    load_project(tmp_path, no_cache=True)

    independent(["myapp.billing", "myapp.orders"])


def test_independent_indirect_reports_chains_through_shared_modules(
    write_modules, tmp_path: Path
) -> None:
    _features(write_modules, tmp_path, billing_source="from myapp.shared import helpers\n")
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        independent(["myapp.billing", "myapp.orders"], indirect=True)

    assert [violation.message for violation in error.value.violations] == [
        "myapp.billing.invoice → myapp.shared.helpers → myapp.orders.order"
    ]


def test_independent_indirect_passes_when_shared_code_stays_neutral(
    write_modules, tmp_path: Path
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.billing.invoice": "from myapp.shared import helpers\n",
            "myapp.orders.order": "from myapp.shared import helpers\n",
            "myapp.shared.helpers": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    independent(["myapp.billing", "myapp.orders"], indirect=True)


def test_independent_indirect_follows_the_package_init(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.billing.invoice": "from myapp.shared import helpers\n",
            "myapp.orders.order": "",
            "myapp.shared": "from myapp.orders import order\n",
            "myapp.shared.helpers": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        independent(["myapp.billing", "myapp.orders"], indirect=True)

    assert [violation.message for violation in error.value.violations] == [
        "myapp.billing.invoice → myapp.shared → myapp.orders.order"
    ]


def test_independent_indirect_builds_the_dependency_graph_once(
    write_modules, tmp_path: Path, monkeypatch
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.billing.invoice": "from myapp.shared import helpers\n",
            "myapp.orders.order": "",
            "myapp.shared": "from myapp.orders import order\n",
            "myapp.shared.helpers": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    calls: list[object] = []
    build = query_module._dependency_graph

    def counting_build(graph):
        calls.append(graph)
        return build(graph)

    monkeypatch.setattr(query_module, "_dependency_graph", counting_build)

    with pytest.raises(AssertionError):
        independent(["myapp.billing", "myapp.orders"], indirect=True)

    assert len(calls) == 1

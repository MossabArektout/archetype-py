"""Tests for top-level public API exports."""

from __future__ import annotations

import warnings

import pytest

import archetype
from archetype import module
from archetype.analysis.coverage import IncompleteAnalysisError
from archetype.analysis.imports import ImportGraphBuildError
from archetype.dsl.query import load_project
from archetype.rule import registry


def test_module_is_exported() -> None:
    """from archetype import module should work and return a callable."""
    # The fix ensures module is the real function, not None
    assert callable(module)
    assert module.__name__ == "module"


def test_every_name_in_all_is_importable() -> None:
    for name in archetype.__all__:
        assert getattr(archetype, name) is not None


def test_errors_raised_by_run_are_exported() -> None:
    assert archetype.ImportGraphBuildError is ImportGraphBuildError
    assert archetype.IncompleteAnalysisError is IncompleteAnalysisError
    assert {"ImportGraphBuildError", "IncompleteAnalysisError"} <= set(archetype.__all__)


@pytest.mark.parametrize(
    ("name", "original", "replacement"),
    [("load_project", load_project, "archetype.run()"), ("registry", registry, "internal")],
)
def test_deprecated_names_still_import_with_a_warning(
    name: str, original: object, replacement: str
) -> None:
    assert name not in archetype.__all__

    with pytest.warns(DeprecationWarning, match=rf"archetype\.{name} is deprecated") as record:
        value = getattr(archetype, name)
    assert value is original
    assert replacement in str(record[0].message)
    # The warning points at the code that used the name, not at archetype.
    assert record[0].filename == __file__

    with pytest.warns(DeprecationWarning, match=rf"archetype\.{name} is deprecated"):
        exec(f"from archetype import {name}", {})


def test_star_import_does_not_warn() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        exec("from archetype import *", {})


def test_unknown_attribute_is_still_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match="no attribute 'not_a_name'"):
        archetype.not_a_name  # noqa: B018

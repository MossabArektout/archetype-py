"""Tests for the built-in module boundary rule."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from archetype.analysis.pattern import (
    clear_pattern_diagnostics,
    get_pattern_diagnostics,
)
from archetype.dsl.query import load_project
from archetype.rules import module


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


def _make_project_copy(tmp_path: Path) -> Path:
    project_path = tmp_path / "project"
    shutil.copytree(_fixture_root() / "simple_project", project_path / "simple_project")
    return project_path


def test_only_imported_within_raises_for_outside_api_access(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError):
        module("simple_project.internal").only_imported_within("simple_project.services")


def test_only_imported_within_passes_for_allowed_services_access(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    api_file = project_path / "simple_project" / "api.py"
    original = api_file.read_text(encoding="utf-8")
    filtered = "\n".join(
        line
        for line in original.splitlines()
        if "simple_project.internal" not in line
    )
    api_file.write_text(filtered + "\n", encoding="utf-8")

    load_project(project_path)
    module("simple_project.internal").only_imported_within("simple_project.services")


def test_boundary_violation_message_names_source_and_protected_target(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError) as excinfo:
        module("simple_project.internal").only_imported_within("simple_project.services")

    violations = getattr(excinfo.value, "violations", [])
    assert violations
    assert "simple_project.api" in violations[0].message
    assert "simple_project.internal.tokens" in violations[0].message
    assert "outside" in violations[0].message


def test_only_imported_within_allows_a_protected_package_to_import_itself(
    write_modules, tmp_path: Path
) -> None:
    # The allowed parent (myapp.allowed) does not contain the protected
    # package, but myapp.prot importing its own submodules is not an import
    # from outside it.
    write_modules(
        tmp_path,
        {
            "myapp.prot.core": "from myapp.prot.inner import z\n",
            "myapp.prot.inner.z": "",
            "myapp.allowed.use": "from myapp.prot import core\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    module("myapp.prot").only_imported_within("myapp.allowed")


def test_only_imported_within_keeps_separate_protected_packages_apart(
    write_modules, tmp_path: Path
) -> None:
    # One wildcard pattern can protect several modules; they still may not
    # import each other.
    write_modules(
        tmp_path,
        {
            "myapp.a.internal": "from myapp.b import internal\n",
            "myapp.b.internal": "",
            "myapp.main": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        module("myapp.**.internal").only_imported_within("myapp.main")

    violation = error.value.violations[0]
    assert (violation.module, violation.target) == ("myapp.a.internal", "myapp.b.internal")


def test_only_imported_within_accepts_several_parents(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.core": "",
            "myapp.api.views": "from myapp import core\n",
            "myapp.workers.jobs": "from myapp import core\n",
            "myapp.cli": "from myapp import core\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        module("myapp.core").only_imported_within("myapp.api", "myapp.workers")

    violations = error.value.violations
    assert [(violation.module, violation.target) for violation in violations] == [
        ("myapp.cli", "myapp.core")
    ]
    assert "(allowed only within 'myapp.api' or 'myapp.workers')" in violations[0].message


def test_only_imported_within_warns_for_each_parent_that_matches_nothing(
    write_modules, tmp_path: Path
) -> None:
    write_modules(tmp_path, {"myapp.core": "", "myapp.api": "from myapp import core\n"})
    load_project(tmp_path, no_cache=True)
    clear_pattern_diagnostics()

    module("myapp.core").only_imported_within("myapp.api", "myapp.missing")

    diagnostics = get_pattern_diagnostics()
    assert any("myapp.missing" in message for message in diagnostics)
    assert not any("'myapp.api'" in message for message in diagnostics)

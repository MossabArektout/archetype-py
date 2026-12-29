"""Tests for built-in naming convention rules."""

from __future__ import annotations

import shutil
import sys
import threading
import warnings
from pathlib import Path

import pytest

from archetype.dsl.query import load_project
from archetype.rules import classes_in, functions_in


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


def _make_project_copy(tmp_path: Path) -> Path:
    project_path = tmp_path / "project"
    shutil.copytree(_fixture_root() / "simple_project", project_path / "simple_project")
    return project_path


def test_classes_all_match_raises_for_badly_named_class(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError):
        classes_in("simple_project.services").all_match(r".*Service$")


def test_classes_all_match_passes_when_only_user_service_exists(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    services_file = project_path / "simple_project" / "services.py"
    services_file.write_text(
        "\n".join(
            [
                '"""Service layer for the simple fixture project."""',
                "",
                "from simple_project import db",
                "from simple_project.internal import tokens",
                "",
                "class UserService:",
                '    """Service class following the expected naming convention."""',
                "",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    load_project(project_path)
    classes_in("simple_project.services").all_match(r".*Service$")


def test_functions_must_include_passes_when_handle_exists(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    functions_in("simple_project.api").must_include("handle")


def test_functions_must_include_raises_when_function_missing(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError):
        functions_in("simple_project.services").must_include("handle")


def test_a_naming_violation_names_its_file_only_in_the_file_field(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError) as failure:
        classes_in("simple_project.services").all_match(r".*Service$")

    violations = failure.value.violations
    assert violations
    assert str(tmp_path) not in violations[0].message
    assert violations[0].file is not None


def test_a_missing_function_violation_names_its_file_only_in_the_file_field(
    tmp_path: Path,
) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)

    with pytest.raises(AssertionError) as failure:
        functions_in("simple_project.services").must_include("handle")

    violations = failure.value.violations
    assert violations
    assert str(tmp_path) not in violations[0].message
    assert violations[0].file is not None


def test_naming_rules_ignore_syntax_warning_in_analyzed_code(tmp_path: Path) -> None:
    project_path = tmp_path / "project"
    pkg = project_path / "myapp"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "a.py").write_text(
        'PATTERN = "\\d+"\n\nclass FooService:\n    pass\n\ndef handle():\n    pass\n',
        encoding="utf-8",
    )
    load_project(project_path)

    with warnings.catch_warnings():
        warnings.simplefilter("error", SyntaxWarning)
        classes_in("myapp.a").all_match(r".*Service$")
        functions_in("myapp.a").must_include("handle")


def test_naming_rules_still_raise_on_real_syntax_error(tmp_path: Path) -> None:
    project_path = _make_project_copy(tmp_path)
    load_project(project_path)
    (project_path / "simple_project" / "services.py").write_text(
        "class Broken(:\n    pass\n", encoding="utf-8"
    )

    with pytest.raises(SyntaxError):
        classes_in("simple_project.services").all_match(r".*Service$")


def test_parse_source_ignores_syntax_warning_across_threads(tmp_path: Path) -> None:
    from archetype.analysis.ast_utils import parse_source

    source = b'PATTERN = "\\d+"\nclass FooService:\n    pass\n'
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)
    old_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)

    def worker() -> None:
        try:
            barrier.wait()
            for _ in range(50):
                tree = parse_source(source, str(tmp_path / "a.py"))
                assert isinstance(tree.body, list)
        except BaseException as exc:
            errors.append(exc)

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", SyntaxWarning)
            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
    finally:
        sys.setswitchinterval(old_interval)

    assert not errors

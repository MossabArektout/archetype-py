"""Modules with the same name in several folders are merged, so archetype must say so (#235)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype
from archetype.analysis.coverage import duplicate_modules
from archetype.analysis.imports import build_import_graph
from archetype.check import cli

NO_CYCLES = (
    "from archetype import rule\n"
    "from archetype.rules import no_cycles\n"
    "@rule('no-cycles')\n"
    "def cycles():\n"
    "    no_cycles()\n"
)
HEADLINE = "2 module names are used in more than one folder."


def _write(root: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


def _two_services(root: Path) -> Path:
    return _write(
        root,
        {
            "architecture.py": NO_CYCLES,
            "services/a/src/common/__init__.py": "",
            "services/a/src/common/x.py": "import common.y\n",
            "services/a/src/common/y.py": "",
            "services/b/src/common/__init__.py": "",
            "services/b/src/common/x.py": "",
            "services/b/src/common/y.py": "import common.x\n",
        },
    )


def _names(root: Path) -> list[str]:
    return [item.name for item in duplicate_modules(build_import_graph(root))]


def _run(*args: str):
    return CliRunner().invoke(cli, list(args))


def test_check_explains_the_merged_modules_behind_a_false_cycle(tmp_path: Path) -> None:
    project = _two_services(tmp_path)

    # The second run reads the graph from the cache.
    for result in (_run("check", str(project)), _run("check", str(project))):
        assert result.exit_code == 1
        assert f"Warning: {HEADLINE}" in result.output
        assert (
            "  common.x: services/a/src/common/x.py, services/b/src/common/x.py"
            in result.output.splitlines()
        )
        assert "archetype check services/a" in result.output


def test_the_suggested_fix_removes_the_cycle_and_the_warning(tmp_path: Path) -> None:
    project = _two_services(tmp_path)

    for service in ("services/a", "services/b"):
        _write(project / service, {"architecture.py": NO_CYCLES})
        result = _run("check", str(project / service), "--strict")
        assert result.exit_code == 0, result.output
        assert "more than one folder" not in result.output


def test_excluding_one_copy_clears_the_warning(tmp_path: Path) -> None:
    result = _run("check", str(_two_services(tmp_path)), "--strict", "--exclude", "services/b")

    assert result.exit_code == 0, result.output
    assert "more than one folder" not in result.output


def test_duplicates_fail_a_passing_run_only_under_strict(tmp_path: Path) -> None:
    project = _two_services(tmp_path)
    _write(project, {"services/b/src/common/y.py": ""})

    assert _run("check", str(project)).exit_code == 0
    assert _run("check", str(project), "--strict").exit_code == 1


def test_doctor_lists_duplicate_names(tmp_path: Path) -> None:
    result = _run("doctor", str(_two_services(tmp_path)))

    assert result.exit_code == 0
    assert "Duplicate module names: 2" in result.output
    assert "common.y: services/a/src/common/y.py" in result.output


def test_init_infer_warns(tmp_path: Path) -> None:
    result = _run("init", str(_two_services(tmp_path)), "--infer", "--dry-run")

    assert result.exit_code == 0, result.output
    assert f"Warning: {HEADLINE}" in result.output


def test_python_api_warns(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    archetype.run(_two_services(tmp_path))

    assert f"Warning: {HEADLINE}" in capsys.readouterr().err


@pytest.mark.parametrize(
    "initializer",
    ["", "__path__ = __import__('pkgutil').extend_path(__path__, __name__)\n"],
)
def test_a_package_split_on_purpose_is_not_a_duplicate(tmp_path: Path, initializer: str) -> None:
    project = _write(
        tmp_path,
        {
            "core/src/acme/__init__.py": initializer + "from acme.core import run\n",
            "core/src/acme/core.py": "run = 1\n",
            "plugin/src/acme/__init__.py": initializer,
            "plugin/src/acme/plugin.py": "import acme.core\n",
        },
    )

    assert _names(project) == []


def test_a_namespace_package_split_across_folders_is_not_a_duplicate(tmp_path: Path) -> None:
    project = _write(
        tmp_path,
        {"a/src/acme/one.py": "import acme.two\n", "b/src/acme/two.py": ""},
    )

    assert _names(project) == []


def test_initializers_that_import_in_several_folders_are_duplicates(tmp_path: Path) -> None:
    """``acme`` and ``acme.sub`` form a false cycle although every other name is unique."""
    project = _write(
        tmp_path,
        {
            "a/src/acme/__init__.py": "import acme.sub\n",
            "a/src/acme/sub/__init__.py": "",
            "b/src/acme/__init__.py": "",
            "b/src/acme/sub/__init__.py": "import acme\n",
        },
    )

    assert _names(project) == ["acme", "acme.sub"]


def test_a_module_and_a_package_in_one_folder_are_not_reported(tmp_path: Path) -> None:
    """Checking each folder separately would not help: there is only one."""
    project = _write(
        tmp_path, {"src/app/__init__.py": "", "src/app/x.py": "", "src/app/x/__init__.py": ""}
    )

    assert _names(project) == []


def test_top_level_src_and_lib_are_not_told_to_check_the_same_folder(tmp_path: Path) -> None:
    project = _write(
        tmp_path,
        {
            "architecture.py": NO_CYCLES,
            "src/common/__init__.py": "",
            "src/common/x.py": "",
            "lib/common/__init__.py": "",
            "lib/common/x.py": "",
        },
    )

    result = _run("check", str(project))

    assert "1 module name is used in more than one folder" in result.output
    assert "check each project separately" not in result.output
    assert "--exclude" in result.output

"""``archetype check``, the pytest plugin and ``archetype.run()`` give the same verdict.

Each case is a project where one of them used to pass while another failed, or
where all of them passed without checking anything.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype
from archetype.check import cli

pytest_plugins = ("pytester",)

_HEADER = """
import time
from pathlib import Path
from archetype import RuleResult, Violation, imports, rule, warn
from archetype.rules import classes_in, functions_in, no_cycles

"""
_NO_DB = "@rule('r')\ndef r():\n    imports('myapp.**').must_not_import('myapp.db')\n"
_NAMING = "@rule('r')\ndef r():\n    classes_in('myapp.models').all_match('[A-Z][A-Za-z]*')\n"
_VIOLATION = "Violation(module='m', file=Path('myapp/a.py'), line=1, message='bad')"


def _write(root: Path, files: dict[str, str]) -> None:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


def _cli(root: Path, *args: str) -> str:
    result = CliRunner().invoke(cli, ["check", str(root), "--format", "json", *args])
    payload = json.loads(result.stdout)
    (entry,) = payload["rules"]
    assert (result.exit_code == 0) == (entry["status"] in {"passed", "warned", "skipped"})
    return "failed" if entry["status"] == "timeout" else entry["status"]


def _api(root: Path) -> str:
    (result,) = archetype.run(root).results
    if result.warned:
        return "warned"
    return "passed" if result.passed else "failed"


def _pytest(pytester: pytest.Pytester) -> str:
    outcomes = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider").parseoutcomes()
    (outcome,) = [name for name in outcomes if name not in {"warnings", "warning"}]
    return "warned" if outcome == "xfailed" else outcome


def _verdicts(pytester: pytest.Pytester) -> set[str]:
    root = pytester.path
    return {_cli(root), _api(root), _pytest(pytester)}


_PACKAGE = {"myapp/__init__.py": "", "myapp/a.py": "import myapp.db\n", "myapp/db.py": ""}


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        pytest.param(_NO_DB, "failed", id="violation"),
        pytest.param("@rule('r')\ndef r():\n    return []\n", "passed", id="empty-list"),
        pytest.param(f"@rule('r')\ndef r():\n    return [{_VIOLATION}]\n", "failed", id="list"),
        pytest.param(
            "@rule('r')\n@warn\ndef r():\n"
            "    imports('myapp.a').must_not_import('myapp.db')\n",
            "warned",
            id="warn",
        ),
        pytest.param(
            "@rule('r', timeout=0.1)\ndef r():\n    time.sleep(0.6)\n", "failed", id="timeout"
        ),
        pytest.param(
            "@rule('r')\ndef r():\n    return RuleResult(name='r', passed=False)\n",
            "failed",
            id="failed-rule-result",
        ),
        pytest.param(f"@rule('r')\ndef r():\n    yield {_VIOLATION}\n", "failed", id="yield"),
        pytest.param("@rule('r')\nasync def r():\n    assert False\n", "failed", id="async"),
        pytest.param("@rule('r')\ndef r():\n    return False\n", "failed", id="false"),
        pytest.param("@rule('r')\ndef r():\n    return ['bad']\n", "failed", id="strings"),
    ],
)
def test_rule_outcomes(pytester: pytest.Pytester, rules: str, expected: str) -> None:
    _write(pytester.path, {**_PACKAGE, "architecture.py": _HEADER + rules})

    assert _verdicts(pytester) == {expected}


@pytest.mark.parametrize("container", ["", "src/", "lib/", "services/billing/src/"])
@pytest.mark.parametrize(("class_name", "expected"), [("bad_name", "failed"), ("Good", "passed")])
def test_naming_rules_read_files_in_every_layout(
    pytester: pytest.Pytester, container: str, class_name: str, expected: str
) -> None:
    _write(
        pytester.path,
        {
            f"{container}myapp/__init__.py": "",
            f"{container}myapp/models.py": f"class {class_name}:\n    pass\n",
            "architecture.py": _HEADER + _NAMING,
        },
    )

    assert _verdicts(pytester) == {expected}


@pytest.mark.parametrize(
    "pattern",
    [
        "/src/myapp/legacy",
        "src/myapp/legacy",
        "src/myapp/legacy/",
        "/src/myapp/legacy/*",
        "myapp/legacy",
        "legacy",
    ],
)
def test_exclude_in_a_src_layout_whichever_front_end_builds_the_cache(
    pytester: pytest.Pytester, pattern: str
) -> None:
    root = pytester.path
    _write(
        root,
        {
            "src/myapp/__init__.py": "",
            "src/myapp/db.py": "",
            "src/myapp/ok.py": "",
            "src/myapp/legacy/__init__.py": "",
            "src/myapp/legacy/old.py": "import myapp.db\n",
            "archetype.toml": f'[check]\nexclude = ["{pattern}"]\n',
            "architecture.py": _HEADER + _NO_DB,
        },
    )

    assert _pytest(pytester) == "passed"
    assert _cli(root) == "passed"
    assert _cli(root, "--no-cache") == "passed"
    assert _api(root) == "passed"

    (root / "archetype.toml").unlink()
    assert _verdicts(pytester) == {"failed"}


def test_pytest_shows_the_message_of_a_plain_assert(pytester: pytest.Pytester) -> None:
    rules = "@rule('r')\ndef r():\n    assert 1 == 2, 'one is not two'\n"
    _write(pytester.path, {**_PACKAGE, "architecture.py": _HEADER + rules})

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    result.assert_outcomes(failed=1)
    assert "one is not two" in result.stdout.str()


def test_pytest_imports_the_helpers_beside_each_rules_file(pytester: pytest.Pytester) -> None:
    rules = "import arch_helpers\n@rule('{0}')\ndef r():\n    assert arch_helpers.NAME == '{0}'\n"
    for name in ("first", "second"):
        _write(
            pytester.path / name,
            {
                f"{name}_app/__init__.py": "",
                "arch_helpers.py": f"NAME = '{name}'\n",
                "architecture.py": _HEADER + rules.format(name),
            },
        )

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    result.assert_outcomes(passed=2)


def test_nothing_to_check_is_an_error(pytester: pytest.Pytester) -> None:
    rules = "@rule('r')\ndef r():\n    no_cycles()\n"
    _write(pytester.path, {"architecture.py": _HEADER + rules})

    result = CliRunner().invoke(cli, ["check", str(pytester.path)])
    assert result.exit_code == 1
    assert "no Python modules found" in result.output
    with pytest.raises(ValueError, match="no Python modules found"):
        archetype.run(pytester.path)
    collected = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")
    assert collected.ret != 0
    assert "no Python modules found" in collected.stdout.str()


def test_run_rejects_an_unknown_group_and_an_empty_rule_list(tmp_path: Path) -> None:
    _write(tmp_path, {**_PACKAGE, "architecture.py": _HEADER + _NO_DB})

    with pytest.raises(ValueError, match="No rules in group 'typo'"):
        archetype.run(tmp_path, group="typo")
    with pytest.raises(ValueError, match="defines no rules"):
        archetype.run(tmp_path, rules=[])


def test_package_outside_the_nested_src_folder_is_reported(
    pytester: pytest.Pytester, capsys: pytest.CaptureFixture[str]
) -> None:
    root = pytester.path
    _write(
        root,
        {
            "backend/app/__init__.py": "",
            "backend/app/sub/__init__.py": "",
            "backend/tests/__init__.py": "",
            "tools/src/helper/__init__.py": "",
            "architecture.py": _HEADER + "@rule('r')\ndef r():\n    no_cycles()\n",
        },
    )
    expected = "Not analyzed, so no rule checks: backend/app. "

    checked = CliRunner().invoke(cli, ["check", str(root)])
    assert checked.exit_code == 0
    assert expected in checked.output
    assert CliRunner().invoke(cli, ["check", str(root), "--strict"]).exit_code == 1
    assert "Not analyzed: backend/app\n" in CliRunner().invoke(cli, ["doctor", str(root)]).output
    capsys.readouterr()
    archetype.run(root)
    assert expected in capsys.readouterr().err
    assert expected in pytester.runpytest_inprocess("-p", "no:cacheprovider").stdout.str()

    excluded = CliRunner().invoke(cli, ["check", str(root), "--strict", "--exclude", "/backend/"])
    assert excluded.exit_code == 0
    assert "Not analyzed" not in excluded.output


def test_since_covers_a_top_level_module_beside_src(tmp_path: Path) -> None:
    """``@since`` looked only below ``src/``, so this violation counted as old."""
    rules = (
        "from archetype import since\n@rule('r')\n@since('2000-01-01')\ndef r():\n"
        "    imports('app').must_not_import('myapp.db')\n"
    )
    _write(
        tmp_path,
        {
            "app.py": "import myapp.db\n",
            "src/myapp/__init__.py": "",
            "src/myapp/db.py": "",
            "architecture.py": _HEADER + rules,
        },
    )
    import subprocess

    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for command in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run([*git, *command], cwd=tmp_path, check=True, capture_output=True)

    assert not archetype.run(tmp_path).passed

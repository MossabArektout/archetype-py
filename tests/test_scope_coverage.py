"""Regression tests: never pass vacuously when the code imports from another root.

Running archetype from a repository root whose code lives in ``backend/app``
(the FastAPI full-stack template) or in ``netbox/`` (NetBox) used to resolve
none of the project's own imports, write a one-rule ``architecture.py`` from
``init --infer``, and report every rule as passing.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.analysis.coverage import scope_coverage
from archetype.analysis.imports import build_import_graph
from archetype.check import cli

RULES = (
    "from archetype import imports, rule\n"
    "@rule('api-not-db')\n"
    "def api_not_db():\n"
    "    imports('backend.app.api').must_not_import('backend.app.db')\n"
)


def _split_runner() -> CliRunner:
    """A runner that keeps stderr apart from stdout. click before 8.2 mixes them by default."""
    if "mix_stderr" in inspect.signature(CliRunner).parameters:
        return CliRunner(mix_stderr=False)
    return CliRunner()


def _write(root: Path, files: dict[str, str]) -> Path:
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


def _nested_backend(root: Path) -> Path:
    """The full-stack FastAPI template's shape: code in backend/app, imported as `app`."""
    return _write(
        root,
        {
            "backend/app/__init__.py": "",
            "backend/app/api/__init__.py": "",
            "backend/app/api/routes.py": "from app.db import session\nfrom app import crud\n",
            "backend/app/db/__init__.py": "",
            "backend/app/db/session.py": "import json\n",
            "backend/app/crud.py": "from app.db.session import json\n",
            "frontend/build.py": "print('not python code of the backend')\n",
        },
    )


def _check(path: Path, *args: str):
    return CliRunner().invoke(cli, ["check", str(path), "--no-cache", *args])


def test_check_fails_instead_of_passing_when_imports_resolve_against_another_root(
    tmp_path: Path,
) -> None:
    project = _nested_backend(tmp_path)
    (project / "architecture.py").write_text(RULES, encoding="utf-8")

    result = _check(project)

    assert result.exit_code == 1
    assert (
        "Error: 4 imports of the project's own modules did not resolve" in result.output
    )
    assert "backend/app/api/routes.py:1 imports app.db.session" in result.output
    assert "which archetype calls backend.app.db.session" in result.output
    assert "archetype check backend" in result.output
    assert "passed" not in result.output  # no report that could read as a pass


def test_check_passes_from_the_real_import_root(tmp_path: Path) -> None:
    backend = _nested_backend(tmp_path) / "backend"
    (backend / "architecture.py").write_text(
        RULES.replace("backend.app", "app"), encoding="utf-8"
    )

    result = _check(backend)

    assert result.exit_code == 1  # the rule now sees api -> db
    assert "imports app.db.session" in result.output
    assert "did not resolve" not in result.output


def test_cached_graph_keeps_the_finding(tmp_path: Path) -> None:
    project = _nested_backend(tmp_path)
    (project / "architecture.py").write_text(RULES, encoding="utf-8")
    runner = CliRunner()

    first = runner.invoke(cli, ["check", str(project)])
    second = runner.invoke(cli, ["check", str(project)])

    assert first.exit_code == second.exit_code == 1
    assert "did not resolve" in second.output


@pytest.mark.parametrize(
    "files",
    [
        # A one-module project with no internal imports at all.
        {"tool.py": "import json\nimport os.path\n"},
        # A local module named like the standard library.
        {
            "myapp/__init__.py": "",
            "myapp/json/__init__.py": "",
            "myapp/json/decoder.py": "",
            "myapp/main.py": "import json.decoder\nfrom myapp.json import decoder\n",
        },
        # A subpackage named like a third-party library (Saleor's graphql/,
        # edx-platform's cms/lib/xblock/): `import graphql.error` is the library.
        {
            "myapp/__init__.py": "",
            "myapp/graphql/__init__.py": "",
            "myapp/graphql/error.py": "",
            "myapp/views.py": "import graphql.error\n",
        },
        # A src/ layout and a flat package import their own modules normally.
        {
            "src/pkg/__init__.py": "",
            "src/pkg/a.py": "from pkg import b\n",
            "src/pkg/b.py": "",
        },
            {
            "core/src/myapp/__init__.py": "",
            "core/src/myapp/db.py": "import sqlalchemy.orm\n",
            "providers/compat/src/myapp/compat/__init__.py": "",
            "providers/compat/src/myapp/compat/sqlalchemy/__init__.py": "",
            "providers/compat/src/myapp/compat/sqlalchemy/orm.py": "x = 1\n",
        },
    ],
    ids=[
        "no-internal-imports",
        "stdlib-name",
        "third-party-name",
        "src-layout",
        "split-package",
    ],
)
def test_legitimate_projects_are_not_flagged(
    tmp_path: Path, files: dict[str, str]
) -> None:
    project = _write(tmp_path, files)
    (project / "architecture.py").write_text(
        "from archetype import rule\nfrom archetype.rules import no_cycles\n"
        "@rule('c')\ndef c():\n    no_cycles()\n",
        encoding="utf-8",
    )

    result = _check(project, "--strict")

    assert result.exit_code == 0, result.output
    assert "did not resolve" not in result.output
    assert scope_coverage(build_import_graph(project)).is_complete


def _mostly_resolved_with_vendored_tree(root: Path) -> Path:
    """Most imports resolve; one plain folder holds code that imports itself absolutely."""
    return _write(
        root,
        {
            "myapp/__init__.py": "",
            "myapp/a.py": "from myapp import b\n",
            "myapp/b.py": "from myapp import c\n",
            "myapp/c.py": "",
            "third_party/vendored/__init__.py": "",
            "third_party/vendored/core.py": "from vendored.util import helper\n",
            "third_party/vendored/util.py": "def helper(): ...\n",
            "architecture.py": "from archetype import imports, rule\n@rule('r')\n"
            "def r():\n    imports('myapp.c').must_not_import('myapp.a')\n",
        },
    )


def test_partly_misrooted_project_warns_and_fails_only_under_strict(
    tmp_path: Path,
) -> None:
    project = _mostly_resolved_with_vendored_tree(tmp_path)

    relaxed = _check(project)
    strict = _check(project, "--strict")

    assert relaxed.exit_code == 0
    assert (
        "Warning: 1 import of the project's own modules did not resolve"
        in relaxed.output
    )
    assert "--exclude" in relaxed.output
    assert strict.exit_code == 1


def test_excluding_the_vendored_tree_clears_the_warning(tmp_path: Path) -> None:
    project = _mostly_resolved_with_vendored_tree(tmp_path)

    result = _check(project, "--strict", "--exclude", "third_party")

    assert result.exit_code == 0, result.output
    assert "did not resolve" not in result.output


def test_init_infer_refuses_to_write_rules_from_an_incomplete_analysis(
    tmp_path: Path,
) -> None:
    project = _nested_backend(tmp_path)

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])

    assert result.exit_code == 1
    assert "Error:" in result.output and "archetype check backend" in result.output
    assert not (project / "architecture.py").exists()


def test_add_template_refuses_an_incomplete_analysis(tmp_path: Path) -> None:
    project = _nested_backend(tmp_path)

    result = CliRunner().invoke(
        cli, ["add", "fastapi-best-practices", str(project), "--package", "backend.app"]
    )

    assert result.exit_code == 1
    assert "did not resolve" in result.output
    assert not (project / "architecture.py").exists()


def test_doctor_reports_unresolved_own_imports(tmp_path: Path) -> None:
    project = _nested_backend(tmp_path)

    result = CliRunner().invoke(cli, ["doctor", str(project)])

    assert result.exit_code == 0
    assert "Unresolved own imports: 4" in result.output
    assert "archetype check backend" in result.output


def test_doctor_reports_zero_for_a_resolved_project(tmp_path: Path) -> None:
    backend = _nested_backend(tmp_path) / "backend"

    result = CliRunner().invoke(cli, ["doctor", str(backend)])

    assert "Unresolved own imports: 0" in result.output


def test_python_api_raises_instead_of_reporting_a_pass(tmp_path: Path) -> None:
    import archetype
    from archetype.analysis.coverage import IncompleteAnalysisError

    project = _nested_backend(tmp_path)
    (project / "architecture.py").write_text(RULES, encoding="utf-8")

    with pytest.raises(IncompleteAnalysisError, match="archetype check backend"):
        archetype.run(project)


def test_init_infer_warns_about_packages_it_did_not_analyze(tmp_path: Path) -> None:
    project = _write(
        tmp_path,
        {
            "tools/src/helper/__init__.py": "",
            "tools/src/helper/run.py": "x = 1\n",
            "backend/app/__init__.py": "",
            "backend/app/main.py": "x = 1\n",
        },
    )

    written = CliRunner().invoke(cli, ["init", str(project), "--infer"])
    checked = _check(project)

    warnings = [line for line in checked.output.splitlines() if "Not analyzed" in line]
    assert written.exit_code == 0, written.output
    assert warnings and "backend/app" in warnings[0]
    assert warnings[0] in written.output.splitlines()


def _warning_lines(output: str) -> list[str]:
    lines = output.splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith("Warning:"))
    return [line for line in lines[start:] if line][:5]


def test_init_infer_warns_about_imports_that_did_not_resolve(tmp_path: Path) -> None:
    """Too few to stop the run, so nothing used to mention them."""
    project = _write(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "",
            "app/b.py": "import app.a\n",
            "app/c.py": "import app.a\n",
            "tools/svc/__init__.py": "",
            "tools/svc/core.py": "",
            "tools/svc/run.py": "import svc.core\n",
        },
    )

    written = CliRunner().invoke(cli, ["init", str(project), "--infer"])
    checked = _check(project)

    assert written.exit_code == 0, written.output
    assert "tools/svc/run.py:1 imports svc.core" in written.output
    assert _warning_lines(written.output) == _warning_lines(checked.output)


def test_init_infer_warns_about_modules_the_packages_setting_leaves_out(tmp_path: Path) -> None:
    project = _write(
        tmp_path,
        {
            "archetype.toml": 'packages = ["models"]\n',
            "models/__init__.py": "",
            "models/a.py": "",
            "app.py": "",
        },
    )

    written = CliRunner().invoke(cli, ["init", str(project), "--infer"])

    warning = "Warning: Left out of scope: app.py"
    assert written.exit_code == 0, written.output
    assert warning in written.output.splitlines()
    assert warning in _check(project).output.splitlines()


@pytest.mark.parametrize("extra", [[], ["--dry-run"]])
def test_init_infer_names_modules_the_rules_do_not_cover(
    tmp_path: Path, extra: list[str]
) -> None:
    project = _write(
        tmp_path,
        {
            "models/__init__.py": "",
            "models/a.py": "",
            "app.py": "import models.a\n",
            "worker.py": "",
            "test_app.py": "",
            "setup.py": "",
        },
    )

    result = _split_runner().invoke(cli, ["init", str(project), "--infer", *extra])

    note = "Note: the rules only cover models. Not covered: app, worker."
    assert result.exit_code == 0, result.output
    assert note in result.stderr.splitlines()
    assert note not in result.stdout  # --dry-run output stays valid Python


def test_init_infer_is_silent_when_every_package_is_analyzed(tmp_path: Path) -> None:
    project = _write(
        tmp_path,
        {"src/helper/__init__.py": "", "src/helper/run.py": "x = 1\n"},
    )

    result = _split_runner().invoke(cli, ["init", str(project), "--infer"])

    assert result.exit_code == 0, result.output
    assert result.stderr == ""

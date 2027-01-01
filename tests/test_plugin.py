"""Tests for the Archetype pytest plugin."""

from __future__ import annotations

from pathlib import Path

pytest_plugins = ("pytester",)


def _write_simple_project(root: Path) -> None:
    package = root / "simple_project"
    package.mkdir(parents=True, exist_ok=True)

    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "main.py").write_text(
        "from simple_project import api\n",
        encoding="utf-8",
    )
    (package / "api.py").write_text(
        "from simple_project import services\nfrom simple_project import db\n",
        encoding="utf-8",
    )
    (package / "services.py").write_text(
        "from simple_project import db\n",
        encoding="utf-8",
    )
    (package / "db.py").write_text("", encoding="utf-8")


def test_plugin_collects_rules_as_individual_test_items(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('rule-one')",
                "def _rule_one() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
                "@rule('rule-two')",
                "def _rule_two() -> None:",
                "    imports('simple_project.services').must_not_import('simple_project.main')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("--collect-only", "-q")

    result.stdout.fnmatch_lines(["*rule-one*", "*rule-two*", "*2 tests collected*"])


def test_plugin_rule_pass_is_reported_as_passing_test(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('main-not-db')",
                "def _rule_main_not_db() -> None:",
                "    imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q")

    result.stdout.fnmatch_lines(["*1 passed*"])


def test_plugin_rule_failure_shows_violation_message(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-not-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q")

    result.stdout.fnmatch_lines(
        [
            "*Rule 'api-not-db' violations:*",
            "*simple_project.api -> simple_project.db*",
            "*1 failed*",
        ]
    )


def test_plugin_unmatched_pattern_is_xfailed_not_passed(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('tests-rule')",
                "def _rule_tests() -> None:",
                "    imports('tests.**').must_not_import('simple_project.api')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q", "-ra")

    result.assert_outcomes(xfailed=1)
    result.stdout.fnmatch_lines(["*matched 0 modules*"])


def test_plugin_rule_policy_warning_reports_xfailed_test(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-not-db')",
                "def _rule_api_not_db() -> None:",
                "    imports('simple_project.api').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (pytester.path / "archetype.toml").write_text(
        "\n".join(
            [
                "[rules]",
                '"api-not-db" = "warning"',
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q")

    result.stdout.fnmatch_lines(["*1 xfailed*"])


def test_plugin_rule_policy_off_reports_skipped_test(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import rule",
                "",
                "@rule('disabled-rule')",
                "def _disabled_rule() -> None:",
                "    raise RuntimeError('should not run')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (pytester.path / "archetype.toml").write_text(
        "\n".join(
            [
                '[rules."disabled-rule"]',
                'policy = "off"',
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q")

    result.stdout.fnmatch_lines(["*1 skipped*"])


def test_plugin_warns_when_a_rules_policy_names_no_rule(pytester) -> None:
    """Printed output is hidden during collection, so it is a pytest warning."""
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "from archetype import imports, rule\n"
        "@rule('main-not-db')\n"
        "def _main_not_db() -> None:\n"
        "    imports('simple_project.main').must_not_import('simple_project.db')\n",
        encoding="utf-8",
    )
    (pytester.path / "archetype.toml").write_text(
        '[rules]\n"main-not-bd" = "off"\n', encoding="utf-8"
    )

    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")

    result.stdout.fnmatch_lines(
        ["*archetype: unknown rule 'main-not-bd' in archetype.toml*Did you mean 'main-not-db'?*"]
    )


def test_plugin_shows_allowed_set_summary_once_for_must_only_import_from(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('api-only-services')",
                "def _rule_api_only_services() -> None:",
                "    imports('simple_project.api').must_only_import_from('simple_project.services')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q")

    result.stdout.fnmatch_lines(
        [
            "*Rule 'api-only-services' violations:*",
            "*Allowed imports for 'simple_project.api': simple_project.services.*",
            "*simple_project.api -> simple_project.db*",
            "*1 failed*",
        ]
    )


def test_plugin_nodeid_includes_group_name_when_present(pytester) -> None:
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import group, imports, rule",
                "",
                "with group('Layer boundaries'):",
                "    @rule('api-not-db')",
                "    def _rule_api_not_db() -> None:",
                "        imports('simple_project.main').must_not_import('simple_project.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("--collect-only", "-q")

    result.stdout.fnmatch_lines(["*architecture.py::Layer boundaries::api-not-db*"])


def test_plugin_checks_each_architecture_file_against_its_own_project(pytester) -> None:
    # Two projects in one pytest run. All items are collected before any
    # runs, so a rule must still see the graph of the project its
    # architecture.py belongs to, not the one collected last.
    rule_source = "\n".join(
        [
            "from archetype import imports, rule",
            "",
            "@rule('main-must-not-import-db')",
            "def _main_not_db() -> None:",
            "    imports('simple_project.main').must_not_import('simple_project.db')",
            "",
        ]
    )
    for name, main_source in (
        ("a_broken", "from simple_project import db\n"),
        ("b_clean", "from simple_project import api\n"),
    ):
        project_dir = pytester.path / name
        _write_simple_project(project_dir)
        (project_dir / "simple_project" / "main.py").write_text(main_source, encoding="utf-8")
        (project_dir / "architecture.py").write_text(rule_source, encoding="utf-8")

    result = pytester.runpytest_inprocess("-v")

    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(
        [
            "*a_broken/architecture.py::main-must-not-import-db FAILED*",
            "*b_clean/architecture.py::main-must-not-import-db PASSED*",
        ]
    )



def _write_project_with_migration(root: Path, *, exclude_migrations: bool) -> None:
    # Only the migration imports shop.api, so the rule below fails unless
    # migrations are excluded.
    package = root / "shop"
    (package / "migrations").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("", encoding="utf-8")
    (package / "migrations" / "__init__.py").write_text("", encoding="utf-8")
    (package / "migrations" / "m0001_initial.py").write_text(
        "from shop import api\n", encoding="utf-8"
    )
    if exclude_migrations:
        (root / "archetype.toml").write_text('exclude = ["migrations"]\n', encoding="utf-8")
    (root / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('nothing-imports-the-api')",
                "def _rule() -> None:",
                "    imports('shop').must_not_import('shop.api')",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_plugin_applies_exclude_from_config(pytester) -> None:
    _write_project_with_migration(pytester.path, exclude_migrations=True)

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    result.assert_outcomes(passed=1)


def test_plugin_checks_code_that_is_not_excluded(pytester) -> None:
    _write_project_with_migration(pytester.path, exclude_migrations=False)

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    result.assert_outcomes(failed=1)


def _write_misrooted_project(root: Path) -> None:
    """Code in backend/app that imports itself as `app`, checked from the root."""
    for relative, source in {
        "backend/app/__init__.py": "",
        "backend/app/api.py": "from app import db\n",
        "backend/app/db.py": "from app import models\n",
        "backend/app/models.py": "",
    }.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


def test_plugin_refuses_to_pass_rules_on_unresolved_imports(pytester) -> None:
    """Regression: the pytest path must not pass vacuously either."""
    _write_misrooted_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "from archetype import imports, rule\n"
        "@rule('api-not-db')\n"
        "def api_not_db():\n"
        "    imports('backend.app.api').must_not_import('backend.app.db')\n",
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    assert result.ret != 0
    result.stdout.fnmatch_lines(["*did not resolve*", "*archetype check backend*"])


def test_plugin_ignores_unrelated_architecture_py_in_a_misrooted_project(pytester) -> None:
    """A model-definition architecture.py registers no rules: no archetype error."""
    _write_misrooted_project(pytester.path)
    (pytester.path / "architecture.py").write_text("LAYERS = [64, 128]\n", encoding="utf-8")
    (pytester.path / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    assert result.ret == 0
    result.stdout.no_fnmatch_line("*did not resolve*")


def test_plugin_leaves_architecture_py_that_does_not_import_archetype_alone(pytester) -> None:
    """Regression: an unrelated architecture.py is not run, analyzed or cached.

    Before, the plugin built an import graph for its folder first, so one
    file that does not parse (here Python 2) stopped the whole test run, and
    a graph cache was written inside the package.
    """
    domain = pytester.path / "shop" / "domain"
    domain.mkdir(parents=True)
    (pytester.path / "shop" / "__init__.py").write_text("", encoding="utf-8")
    (domain / "__init__.py").write_text("", encoding="utf-8")
    (domain / "architecture.py").write_text(
        "from pathlib import Path\n"
        "Path(__file__).with_name('ran.txt').write_text('ran')\n",
        encoding="utf-8",
    )
    (domain / "legacy.py").write_text('print "python 2"\n', encoding="utf-8")
    (pytester.path / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    result.assert_outcomes(passed=1)
    assert not (domain / "ran.txt").exists()
    assert not (domain / ".archetype_cache").exists()


def test_plugin_reports_syntax_error_in_a_rules_file(pytester) -> None:
    """A rules file that does not parse is still collected, so the error shows."""
    _write_simple_project(pytester.path)
    (pytester.path / "architecture.py").write_text(
        "from archetype import imports, rule\n"
        "@rule('broken'\n",
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-q", "-p", "no:cacheprovider")

    assert result.ret != 0
    result.stdout.fnmatch_lines(["*architecture.py*"])


def test_plugin_warns_about_modules_with_the_same_name(pytester) -> None:
    for service, x, y in (("a", "import common.y\n", ""), ("b", "", "import common.x\n")):
        package = pytester.path / "services" / service / "src" / "common"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "x.py").write_text(x, encoding="utf-8")
        (package / "y.py").write_text(y, encoding="utf-8")
    (pytester.path / "architecture.py").write_text(
        "from archetype import rule\n"
        "from archetype.rules import no_cycles\n"
        "@rule('no-cycles')\n"
        "def cycles():\n"
        "    no_cycles()\n",
        encoding="utf-8",
    )

    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")

    result.assert_outcomes(failed=1, warnings=1)
    result.stdout.fnmatch_lines(["*archetype: 2 module names are used in more than one folder*"])

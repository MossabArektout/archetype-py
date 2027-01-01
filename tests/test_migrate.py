"""Tests for `archetype migrate import-linter`."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype
from archetype import migrate
from archetype.check import cli

# A small layered project: api -> services -> db, two features, and a
# protected internal package.
PROJECT = {
    "myapp.api.views": "from myapp.services import orders\n",
    "myapp.api.health": "from myapp.db import ping\n",
    "myapp.services.orders": "from myapp.db import session\n",
    "myapp.db.session": "",
    "myapp.db.ping": "",
    "myapp.billing.invoice": "",
    "myapp.orders.cart": "",
    "myapp.core.internal.tokens": "",
    "myapp.core.engine": "from myapp.core.internal import tokens\n",
    "myapp.workers.jobs": "",
}


def _project(root: Path, write_modules, config: str, *, name: str = "pyproject.toml", **extra: str) -> Path:
    write_modules(root, {**PROJECT, **extra})
    (root / name).write_text(textwrap.dedent(config), encoding="utf-8")
    return root


def _migrate(root: Path) -> migrate.Migration:
    return migrate.migrate_import_linter(root)


def _results(root: Path, migration: migrate.Migration) -> dict[str, archetype.RuleResult]:
    """Write the migrated rules and run them the way `archetype check` does."""
    (root / "architecture.py").write_text(migration.content, encoding="utf-8")
    report = archetype.run(root, use_cache=False, config=False)
    return {result.name: result for result in report.results}


def _violations(result: archetype.RuleResult) -> list[tuple[str, str | None]]:
    return sorted((violation.module, violation.target) for violation in result.violations)


def _group_violations(
    results: dict[str, archetype.RuleResult], group: str
) -> set[tuple[str, str | None]]:
    """The violations of every rule in ``group``, the rules of one contract."""
    members = [result for result in results.values() if result.group == group]
    assert members, f"no rules in group {group!r}"
    return {item for result in members for item in _violations(result)}


# --- Reading the configuration -------------------------------------------------


def test_reads_the_pyproject_table(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        textwrap.dedent(
            """
            [tool.importlinter]
            root_packages = ["one", "two"]
            exclude_type_checking_imports = true

            [[tool.importlinter.contracts]]
            id = "first"
            name = "First"
            type = "forbidden"
            source_modules = ["one"]
            forbidden_modules = ["two"]
            """
        ),
        encoding="utf-8",
    )

    config = migrate.load_config(tmp_path / "pyproject.toml")

    assert config.root_packages == ["one", "two"]
    assert config.exclude_type_checking_imports is True
    [contract] = config.contracts
    assert (contract.id, contract.name, contract.type) == ("first", "First", "forbidden")
    assert contract.strings("source_modules") == ["one"]
    assert "name" not in contract.options


def test_reads_ini_with_multi_line_lists_and_comments(tmp_path: Path) -> None:
    (tmp_path / ".importlinter").write_text(
        textwrap.dedent(
            """
            [importlinter]
            root_package = myapp

            [importlinter:contract:layers-one]
            name = My layers
            type = layers
            layers =
                myapp.high
                # a comment between items
                myapp.low
            exhaustive = True
            """
        ),
        encoding="utf-8",
    )

    config = migrate.load_config(tmp_path / ".importlinter")

    assert config.root_packages == ["myapp"]
    assert config.exclude_type_checking_imports is False
    [contract] = config.contracts
    assert (contract.id, contract.name, contract.type) == ("layers-one", "My layers", "layers")
    assert contract.strings("layers") == ["myapp.high", "myapp.low"]
    assert contract.flag("exhaustive", False) is True


def test_reads_importlinter_toml_at_the_top_level(tmp_path: Path) -> None:
    (tmp_path / "importlinter.toml").write_text(
        'root_package = "myapp"\n\n[[contracts]]\nname = "C"\ntype = "independence"\n'
        'modules = ["myapp.a", "myapp.b"]\n',
        encoding="utf-8",
    )

    config = migrate.load_config(tmp_path / "importlinter.toml")

    assert [contract.strings("modules") for contract in config.contracts] == [["myapp.a", "myapp.b"]]


def test_find_config_uses_import_linters_order(tmp_path: Path) -> None:
    (tmp_path / "setup.cfg").write_text("[metadata]\nname = x\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[tool.importlinter]\nroot_package = 'a'\n", encoding="utf-8")
    assert migrate.find_config(tmp_path) == tmp_path / "pyproject.toml"

    (tmp_path / ".importlinter").write_text("[importlinter]\nroot_package = a\n", encoding="utf-8")
    assert migrate.find_config(tmp_path) == tmp_path / ".importlinter"

    (tmp_path / "setup.cfg").write_text("[importlinter]\nroot_package = a\n", encoding="utf-8")
    assert migrate.find_config(tmp_path) == tmp_path / "setup.cfg"


def test_find_config_returns_none_without_configuration(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")

    assert migrate.find_config(tmp_path) is None


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("pyproject.toml", "[tool.importlinter\n", "could not read pyproject.toml"),
        (".importlinter", "no section header\n", "could not read .importlinter"),
        ("pyproject.toml", "[tool.ruff]\n", "has no [tool.importlinter] table"),
        (".importlinter", "[other]\n", "has no [importlinter] section"),
        ("importlinter.toml", "contracts = 3\n", "contracts must be a list of tables"),
        (
            ".importlinter",
            "[importlinter]\nexclude_type_checking_imports = maybe\n",
            "exclude_type_checking_imports must be true or false",
        ),
    ],
)
def test_unreadable_configuration_raises(tmp_path: Path, name: str, text: str, message: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")

    with pytest.raises(migrate.MigrationError, match=message.replace("[", r"\[")):
        migrate.load_config(tmp_path / name)


# --- Forbidden -----------------------------------------------------------------


def test_forbidden_keeps_exceptions_on_the_pairs_that_use_them(
    tmp_path: Path, write_modules
) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "API and workers do not use the database"
        type = "forbidden"
        source_modules = ["myapp.api", "myapp.workers"]
        forbidden_modules = ["myapp.db", "myapp.workers"]
        ignored_imports = [
            "myapp.api.health -> myapp.db.ping",
            "myapp.gone -> myapp.db",
        ]
        """,
        # The workers package appears on both sides. Its internal import is fine.
        **{"myapp.workers.jobs": "from myapp.workers import tools\n", "myapp.workers.tools": ""},
    )

    migration = _migrate(tmp_path)

    content = migration.content
    assert "group(" not in content
    assert migration.rule_names == ["API and workers do not use the database"]
    assert migration.contract_count == 1
    assert 'Allow("myapp.api.health", "myapp.db.ping", reason=' in content
    assert content.count("Allow(") == 1
    assert "#   myapp.gone -> myapp.db  (ignored_imports)" in content

    result = _results(tmp_path, migration)["API and workers do not use the database"]
    # api.views reaches the database through services; health is allowed.
    assert {module for module, _ in _violations(result)} == {"myapp.api.views"}
    assert [(item.module, item.target) for item in result.allowed_imports] == [
        ("myapp.api.health", "myapp.db.ping")
    ]
    assert not result.violation_context  # no stale exception on the other pairs


def test_a_failing_call_does_not_hide_the_next_one(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "No direct imports"
        type = "forbidden"
        source_modules = ["myapp.api", "myapp.workers"]
        forbidden_modules = ["myapp.db", "myapp.services"]
        allow_indirect_imports = true
        """,
        **{"myapp.workers.jobs": "from myapp.db import session\nfrom myapp.services import orders\n"},
    )

    migration = _migrate(tmp_path)

    assert migration.rule_names == ["No direct imports"]
    assert migration.content.count(".must_not_import(") == 1
    [result] = migrate.check_migration(migration, tmp_path)
    assert result.name == "No direct imports"
    assert _violations(result) == [
        ("myapp.api.health", "myapp.db.ping"),
        ("myapp.api.views", "myapp.services.orders"),
        ("myapp.workers.jobs", "myapp.db.session"),
        ("myapp.workers.jobs", "myapp.services.orders"),
    ]


def test_a_contract_with_one_call_is_a_single_rule(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "API does not use the database"
        type = "forbidden"
        source_modules = ["myapp.api"]
        forbidden_modules = ["myapp.db"]
        """,
    )

    migration = _migrate(tmp_path)

    assert "group(" not in migration.content
    assert migration.rule_names == ["API does not use the database"]


def test_forbidden_compares_module_names_before_expanding_wildcards(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Check features"
        type = "forbidden"
        source_modules = ["myapp.*", "myapp.workers"]
        forbidden_modules = ["myapp.*.**", "myapp.workers"]
        allow_indirect_imports = true
        """,
    )

    # Both wildcards translate to myapp.*.**, but they are distinct expressions.
    result = _results(tmp_path, _migrate(tmp_path))["Check features"]
    assert ("myapp.api.health", "myapp.db.ping") in _violations(result)


def test_an_exception_broader_than_its_ignored_import_is_noted(tmp_path: Path, write_modules) -> None:
    # import-linter's "myapp.api -> myapp.db" matches only those two modules;
    # Allow("myapp.api", "myapp.db") also matches the modules beneath them.
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Health may ping"
        type = "forbidden"
        source_modules = ["myapp.api"]
        forbidden_modules = ["myapp.db"]
        allow_indirect_imports = true
        ignored_imports = ["myapp.api -> myapp.db", "myapp.api.health -> myapp.db.ping"]
        """,
    )

    migration = _migrate(tmp_path)

    [(rule, note)] = migration.notes
    assert rule == "Health may ping"
    assert note.startswith('Allow("myapp.api", "myapp.db") also allows myapp.api.health -> myapp.db.ping,')
    assert "'myapp.api -> myapp.db' did not" in note
    assert "# Allow(\"myapp.api\", \"myapp.db\") also allows" in migration.content


def test_forbidden_with_allow_indirect_imports_checks_direct_imports_only(
    tmp_path: Path, write_modules
) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "No direct database use"
        type = "forbidden"
        source_modules = ["myapp.api"]
        forbidden_modules = ["myapp.db"]
        allow_indirect_imports = "True"
        allowed_imports = ["myapp.api.health -> myapp.db.ping"]
        """,
    )

    migration = _migrate(tmp_path)

    assert 'imports("myapp.api").must_not_import(' in migration.content
    assert "Part of the design, carried over from import-linter allowed_imports." in migration.content
    assert _results(tmp_path, migration)["No direct database use"].passed


def test_forbidden_reads_the_deprecated_ignore_imports_name(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [importlinter]
        root_package = myapp

        [importlinter:contract:one]
        name = Health may ping
        type = forbidden
        source_modules = myapp.api.health
        forbidden_modules = myapp.db
        ignore_imports =
            myapp.api.health -> myapp.db.ping
        """,
        name=".importlinter",
    )

    migration = _migrate(tmp_path)

    assert _results(tmp_path, migration)["Health may ping"].passed


def test_forbidden_allows_imports_inside_an_overlapping_package(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Only db uses db"
        type = "forbidden"
        source_modules = ["myapp"]
        forbidden_modules = ["myapp.db"]
        """,
        **{"myapp.db.session": "from myapp.db import ping\n"},
    )

    migration = _migrate(tmp_path)

    assert 'Allow("myapp.db", "myapp.db", reason="Imports within myapp.db' in migration.content
    result = _results(tmp_path, migration)["Only db uses db"]
    assert {module for module, _ in _violations(result)} == {
        "myapp.api.health",
        "myapp.api.views",
        "myapp.services.orders",
    }


def test_forbidden_wildcards_keep_covering_subpackages(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Features do not use the database"
        type = "forbidden"
        source_modules = ["myapp.*"]
        forbidden_modules = ["myapp.db"]
        as_packages = false
        """,
    )

    migration = _migrate(tmp_path)

    # Without as_packages, a wildcard names only the modules it matches.
    assert 'imports("myapp.*").must_not_depend_on("myapp.db")' in migration.content
    assert "as_packages = false" in migration.content


def test_forbidden_wildcard_patterns_include_descendants_like_import_linter(
    tmp_path: Path, write_modules
) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Children do not use the database"
        type = "forbidden"
        source_modules = ["myapp.api"]
        forbidden_modules = ["myapp.*"]
        """,
    )

    migration = _migrate(tmp_path)

    assert 'must_not_depend_on("myapp.*.**"' in migration.content
    result = _results(tmp_path, migration)["Children do not use the database"]
    # myapp.db.ping is a grandchild of myapp: it is covered.
    assert ("myapp.api.health", "myapp.db.ping") in _violations(result)


# --- Layers --------------------------------------------------------------------


def test_layers_are_ordered_with_indirect_imports(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Layers"
        type = "layers"
        layers = ["myapp.api", "myapp.services", "myapp.db"]
        """,
        **{"myapp.db.session": "from myapp.services import orders\n"},
    )

    migration = _migrate(tmp_path)

    assert (
        'layers(["myapp.api", "myapp.services", "myapp.db"]).are_ordered(indirect=True)'
        in migration.content
    )
    # The function is not called layers(), which would shadow the import.
    assert "def layers()" not in migration.content
    result = _results(tmp_path, migration)["Layers"]
    assert ("myapp.db.session", "myapp.services.orders") in _violations(result)


def test_layers_containers_optional_layers_and_exhaustive(tmp_path: Path, write_modules) -> None:
    write_modules(
        tmp_path,
        {
            "shop.one.high": "",
            "shop.one.low": "from shop.one import high\n",
            "shop.two.high": "",
            "shop.two.medium": "",
            "shop.two.low": "",
        },
    )
    (tmp_path / "pyproject.toml").write_text(
        textwrap.dedent(
            """
            [tool.importlinter]
            root_package = "shop"

            [[tool.importlinter.contracts]]
            name = "Each app is layered"
            type = "layers"
            layers = ["high", "(medium)", "low"]
            containers = ["shop.*"]
            exhaustive = true
            """
        ),
        encoding="utf-8",
    )

    migration = _migrate(tmp_path)

    content = migration.content
    # The optional layer is left out where it does not exist.
    assert '        layers(["shop.one.high", "shop.one.low"]).are_ordered(indirect=True)' in content
    assert (
        '        layers(["shop.two.high", "shop.two.medium", "shop.two.low"]).are_ordered(\n'
        "            indirect=True,\n        )"
    ) in content
    assert "The containers shop.* are listed one by one" in content
    assert "exhaustive = true has no archetype equivalent" in content
    assert [rule for rule, _ in migration.notes] == ["Each app is layered"] * 2
    results = _results(tmp_path, migration)
    assert _group_violations(results, "Each app is layered") == {("shop.one.low", "shop.one.high")}


def test_layers_with_independent_and_shared_siblings(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Independent features"
        type = "layers"
        layers = ["myapp.api", "myapp.billing | myapp.orders", "myapp.db"]

        [[tool.importlinter.contracts]]
        name = "Shared features"
        type = "layers"
        layers = ["myapp.api", "myapp.billing : myapp.orders", "myapp.db"]
        """,
        **{"myapp.billing.invoice": "from myapp.orders import cart\n"},
    )

    migration = _migrate(tmp_path)

    content = migration.content
    assert 'layers(["myapp.api", "myapp.billing", "myapp.db"]).are_ordered(indirect=True)' in content
    assert 'layers(["myapp.api", "myapp.orders", "myapp.db"]).are_ordered(indirect=True)' in content
    assert content.count('independent(["myapp.billing", "myapp.orders"], indirect=True)') == 1
    results = _results(tmp_path, migration)
    assert _group_violations(results, "Independent features") == {
        ("myapp.billing.invoice", "myapp.orders.cart")
    }
    assert _group_violations(results, "Shared features") == set()


@pytest.mark.parametrize(
    ("layers", "reason"),
    [
        ('["myapp.api", "myapp.billing | myapp.orders : myapp.db"]', "mixes '|' and ':'"),
        ('["myapp.api", "myapp.*"]', "uses a wildcard"),
        ('["myapp.api", "myapp.a |  | myapp.b"]', "has an empty module name"),
        ("[]", "needs layers"),
        ('["myapp", "click"]', "Its layers include third-party packages (click)"),
        (
            '["myapp.a | myapp.b | myapp.c", "myapp.d | myapp.e | myapp.f", "myapp.g | myapp.h"]',
            "make 18 combinations of layers; the migration writes at most 16",
        ),
    ],
)
def test_layers_that_cannot_be_translated_are_commented(
    tmp_path: Path, write_modules, layers: str, reason: str
) -> None:
    _project(
        tmp_path,
        write_modules,
        f"""
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Odd layers"
        type = "layers"
        layers = {layers}
        """,
    )

    migration = _migrate(tmp_path)

    [(label, message)] = migration.skipped
    assert label == '"Odd layers" (layers)'
    assert reason in message
    assert migration.rule_names == []
    assert '# Not translated: import-linter contract "Odd layers" (layers).' in migration.content


# --- Independence and protected ------------------------------------------------


def test_independence_expands_wildcards_when_the_rule_runs(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Features"
        type = "independence"
        modules = ["myapp.*"]
        ignored_imports = ["myapp.api.views -> myapp.services.orders"]
        """,
    )

    migration = _migrate(tmp_path)

    assert 'independent(\n        [*current_project().modules("myapp.*")],' in migration.content
    assert "from archetype import Allow, current_project, rule" in migration.content
    result = _results(tmp_path, migration)["Features"]
    assert _violations(result) == [
        ("myapp.api.health", "myapp.db.ping"),
        ("myapp.services.orders", "myapp.db.session"),
    ]


def test_independence_needs_two_modules(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Alone"
        type = "independence"
        modules = ["myapp.api"]
        """,
    )

    assert _migrate(tmp_path).skipped == [
        ('"Alone" (independence)', "An independence contract needs at least two modules.")
    ]


def test_independence_of_third_party_packages_is_not_translated(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"
        include_external_packages = true

        [[tool.importlinter.contracts]]
        name = "Clients"
        type = "independence"
        modules = ["myapp.api", "requests"]
        """,
    )

    [(_, reason)] = _migrate(tmp_path).skipped
    assert reason.startswith("Its modules include third-party packages (requests)")


def test_protected_allows_every_listed_importer(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"

        [[tool.importlinter.contracts]]
        name = "Internals"
        type = "protected"
        protected_modules = ["myapp.core.internal", "requests"]
        allowed_importers = ["myapp.core", "myapp.workers"]

        [[tool.importlinter.contracts]]
        name = "Nobody imports the database"
        type = "protected"
        protected_modules = ["myapp.db"]
        allowed_importers = []
        """,
        **{
            "myapp.workers.jobs": "from myapp.core.internal import tokens\n",
            "myapp.api.health": "from myapp.core.internal import tokens\n",
        },
    )

    migration = _migrate(tmp_path)

    content = migration.content
    assert (
        'module("myapp.core.internal").only_imported_within("myapp.core", "myapp.workers")'
        in content
    )
    assert 'module("myapp.db").only_imported_within("myapp.db")' in content
    assert ("Internals", migration.notes[0][1]) == migration.notes[0]
    assert "requests is a third-party package" in migration.notes[0][1]
    results = _results(tmp_path, migration)
    assert _violations(results["Internals"]) == [("myapp.api.health", "myapp.core.internal.tokens")]
    assert _violations(results["Nobody imports the database"]) == [
        ("myapp.services.orders", "myapp.db.session")
    ]


def test_protected_third_party_packages_only_is_not_translated(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"
        include_external_packages = true

        [[tool.importlinter.contracts]]
        name = "Boto"
        type = "protected"
        protected_modules = ["boto"]
        allowed_importers = ["myapp.workers"]
        """,
    )

    [(_, reason)] = _migrate(tmp_path).skipped
    assert "It protects third-party packages (boto)" in reason


# --- What is not translated ----------------------------------------------------


@pytest.mark.parametrize(
    ("contract", "reason"),
    [
        ('type = "acyclic_siblings"\nancestors = ["myapp"]', "no built-in check for cycles between sibling packages"),
        ('type = "private_modules"', "no built-in check for underscore-prefixed modules"),
        ('type = "mypackage.contracts.Custom"', "is not a built-in import-linter contract type"),
        ("", "The contract has no type."),
        ('type = "forbidden"\nsource_modules = ["myapp.api"]', "needs source_modules and forbidden_modules"),
        (
            'type = "forbidden"\nsource_modules = ["myapp.api"]\nforbidden_modules = ["myapp.db"]\n'
            'ignored_imports = ["myapp.api myapp.db"]',
            "is not in the form 'importer -> imported'",
        ),
        (
            'type = "forbidden"\nsource_modules = ["myapp..api"]\nforbidden_modules = ["myapp.db"]',
            "source_modules has an invalid module expression 'myapp..api'",
        ),
        (
            'type = "forbidden"\nsource_modules = ["myapp.api"]\nforbidden_modules = ["myapp.db"]\n'
            'as_packages = "sometimes"',
            "as_packages must be true or false",
        ),
    ],
)
def test_untranslatable_contracts_are_commented_with_the_reason(
    tmp_path: Path, write_modules, contract: str, reason: str
) -> None:
    _project(
        tmp_path,
        write_modules,
        '[tool.importlinter]\nroot_package = "myapp"\n\n[[tool.importlinter.contracts]]\n'
        f'name = "Kept"\n{contract}\n',
    )

    migration = _migrate(tmp_path)

    [(_, message)] = migration.skipped
    assert reason in message
    assert "# Not translated: import-linter contract" in migration.content
    # The original options are kept for reference.
    for key in ("ancestors", "source_modules"):
        if key in contract:
            assert f"#   {key} = " in migration.content
    ast.parse(migration.content)


def test_rule_and_function_names_stay_unique_and_valid(tmp_path: Path, write_modules) -> None:
    contract = '[[tool.importlinter.contracts]]\nname = {name}\ntype = "independence"\nmodules = ["myapp.billing", "myapp.orders"]\n\n'
    _project(
        tmp_path,
        write_modules,
        '[tool.importlinter]\nroot_package = "myapp"\n\n'
        + contract.format(name='"Same"')
        + contract.format(name='"Same"')
        + contract.format(name="'Quotes \" and \\ backslash'")
        + contract.format(name='"class"')
        + contract.format(name='"1st"')
        + contract.format(name='"module"'),
    )

    migration = _migrate(tmp_path)

    assert migration.rule_names == [
        "Same",
        "Same (2)",
        'Quotes " and \\ backslash',
        "class",
        "1st",
        "module",
    ]
    functions = [
        node.name for node in ast.parse(migration.content).body if isinstance(node, ast.FunctionDef)
    ]
    assert functions == ["same", "same_2", "quotes_and_backslash", "contract_class", "contract_1st", "module_2"]
    assert all(result.passed for result in _results(tmp_path, migration).values())


def test_broken_contract_guidance_is_kept_as_a_comment(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [importlinter]
        root_package = myapp

        [importlinter:contract:one]
        name = Features
        type = independence
        modules =
            myapp.billing
            myapp.orders
        broken_contract_guidance =
            Move shared code to myapp.core.
            See the wiki.
        """,
        name="setup.cfg",
    )

    migration = _migrate(tmp_path)

    assert "# When this rule fails: Move shared code to myapp.core. See the wiki.\n@rule(" in migration.content
    assert migration.notes == []


# --- Project-level notes -------------------------------------------------------


def test_reports_type_checking_and_missing_root_packages(tmp_path: Path, write_modules) -> None:
    config = """
        [tool.importlinter]
        root_packages = ["myapp", "other"]

        [[tool.importlinter.contracts]]
        name = "Features"
        type = "independence"
        modules = ["myapp.billing", "myapp.orders"]
        """
    _project(tmp_path, write_modules, config)

    migration = _migrate(tmp_path)

    assert migration.missing_root_packages == ["other"]
    assert migration.type_checking_differs
    assert "# import-linter also checked imports under `if TYPE_CHECKING:`" in migration.content


def test_no_type_checking_note_when_both_tools_agree(tmp_path: Path, write_modules) -> None:
    _project(
        tmp_path,
        write_modules,
        """
        [tool.importlinter]
        root_package = "myapp"
        exclude_type_checking_imports = true

        [[tool.importlinter.contracts]]
        name = "Features"
        type = "independence"
        modules = ["myapp.billing", "myapp.orders"]
        """,
    )

    migration = _migrate(tmp_path)

    assert not migration.type_checking_differs
    assert "TYPE_CHECKING" not in migration.content


# --- Command line --------------------------------------------------------------

CONFIG = """
    [tool.importlinter]
    root_package = "myapp"

    [[tool.importlinter.contracts]]
    name = "API does not use the database"
    type = "forbidden"
    source_modules = ["myapp.api"]
    forbidden_modules = ["myapp.db"]
    ignored_imports = ["myapp.api.health -> myapp.db.ping"]

    [[tool.importlinter.contracts]]
    name = "No sibling cycles"
    type = "acyclic_siblings"
    ancestors = ["myapp"]
    """


def test_cli_lists_migrate_in_top_level_help() -> None:
    result = CliRunner().invoke(cli, ["--help"])

    assert "migrate" in result.output


def test_cli_writes_the_rules_and_reports_what_it_did(tmp_path: Path, write_modules) -> None:
    _project(tmp_path, write_modules, CONFIG)

    result = CliRunner().invoke(cli, ["migrate", "import-linter", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "Read 2 import-linter contracts from pyproject.toml." in result.output
    assert "architecture.py: 1 rule for 1 contract." in result.output
    assert 'Not translated (1), kept as comments in the file:\n  "No sibling cycles" (acyclic_siblings):' in result.output
    assert "Checked against your code: 0 passing, 1 failing." in result.output
    assert "failing: API does not use the database (2 violations)" in result.output
    # `archetype check` agrees with the summary.
    check = CliRunner().invoke(cli, ["check", str(tmp_path), "--no-cache"])
    assert check.exit_code == 1
    assert "API does not use the database" in check.output


def test_cli_dry_run_prints_the_file_and_writes_nothing(tmp_path: Path, write_modules) -> None:
    _project(tmp_path, write_modules, CONFIG)

    result = CliRunner().invoke(cli, ["migrate", "import-linter", str(tmp_path), "--dry-run"])

    assert result.exit_code == 0
    assert result.output.startswith('"""Architecture rules translated from the import-linter')
    assert '@rule("API does not use the database")' in result.output
    assert not (tmp_path / "architecture.py").exists()


def test_cli_reads_the_file_given_with_config(tmp_path: Path, write_modules) -> None:
    _project(tmp_path, write_modules, CONFIG, name="lint.toml")

    result = CliRunner().invoke(
        cli,
        ["migrate", "import-linter", str(tmp_path), "--config", str(tmp_path / "lint.toml"), "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert "translated from the import-linter contracts in lint.toml" in result.output


def test_toml_configuration_can_sit_at_the_top_level_of_any_toml_file(tmp_path: Path) -> None:
    (tmp_path / "lint.toml").write_text(
        '[[contracts]]\nname = "C"\ntype = "independence"\nmodules = ["a", "b"]\n',
        encoding="utf-8",
    )

    assert [contract.name for contract in migrate.load_config(tmp_path / "lint.toml").contracts] == ["C"]


def test_cli_keeps_an_existing_file_unless_confirmed(tmp_path: Path, write_modules) -> None:
    _project(tmp_path, write_modules, CONFIG)
    existing = tmp_path / "architecture.py"
    existing.write_text("# mine\n", encoding="utf-8")

    declined = CliRunner().invoke(cli, ["migrate", "import-linter", str(tmp_path)], input="n\n")

    assert declined.exit_code == 0
    assert "Existing file kept unchanged." in declined.output
    assert existing.read_text(encoding="utf-8") == "# mine\n"

    accepted = CliRunner().invoke(cli, ["migrate", "import-linter", str(tmp_path)], input="y\n")

    assert accepted.exit_code == 0, accepted.output
    assert '@rule("API does not use the database")' in existing.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("config", "modules", "message"),
    [
        (None, PROJECT, "no import-linter configuration found"),
        ('[tool.importlinter]\nroot_package = "myapp"\n', PROJECT, "defines no import-linter contracts"),
        (CONFIG, {}, "no Python modules found"),
    ],
)
def test_cli_fails_clearly(
    tmp_path: Path, write_modules, config: str | None, modules: dict[str, str], message: str
) -> None:
    write_modules(tmp_path, modules)
    if config is not None:
        (tmp_path / "pyproject.toml").write_text(textwrap.dedent(config), encoding="utf-8")

    result = CliRunner().invoke(cli, ["migrate", "import-linter", str(tmp_path)])

    assert result.exit_code == 1
    assert message in result.output
    assert not (tmp_path / "architecture.py").exists()


def test_cli_notes_init_following_when_migrated_forbidden_rule_fails_via_package_init(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            "app": "",
            "app.a": "from app.b.leaf import x\n",
            "app.a.sub": "",
            "app.b": "from app.b.other import y\n",
            "app.b.leaf": "x = 1\n",
            "app.b.other": "import app.c\ny = 1\n",
            "app.c": "",
            "app.c.sub": "",
        },
    )
    (tmp_path / "setup.cfg").write_text(
        textwrap.dedent(
            """
            [importlinter]
            root_package = app

            [importlinter:contract:1]
            name = A must not import C
            type = forbidden
            source_modules =
                app.a
            forbidden_modules =
                app.c
            """
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["migrate", "import-linter", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "failing: A must not import C (1 violation)" in result.output
    assert "__init__.py" in result.output

"""Tests for `archetype init --infer` rule inference."""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import networkx as nx
import pytest
from click.testing import CliRunner

from archetype.analysis.imports import build_import_graph
from archetype.check import cli
from archetype.dsl.query import load_project
from archetype.infer import build_inferred_architecture, infer_architecture
from archetype.rules import independent, no_cycles
from archetype.rules.cycles import MAX_REPORTED_CYCLES


def _project(root: Path, files: dict[str, str]) -> Path:
    """Write a project from {relative path: source}, adding package __init__ files."""
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    for relative in files:
        parent = (root / relative).parent
        while parent != root and not (parent / "__init__.py").exists():
            if parent.name == "src":
                break
            (parent / "__init__.py").write_text("", encoding="utf-8")
            parent = parent.parent
    return root


LAYERED_APP = {
    "myapp/api/routes.py": "from myapp.services import users\n",
    "myapp/services/users.py": "from myapp.repositories import user_repo\n",
    "myapp/repositories/user_repo.py": "from myapp.db import session\n",
    "myapp/db/session.py": "",
}

FEATURE_APP = {
    "shop/api/routes.py": (
        "from shop.billing import invoices\n"
        "from shop.orders import cart\n"
        "from shop.shipping import rates\n"
    ),
    "shop/billing/invoices.py": "from shop.core import money\n",
    "shop/orders/cart.py": "from shop.core import money\n",
    "shop/shipping/rates.py": "from shop.core import config\n",
    "shop/core/money.py": "",
    "shop/core/config.py": "",
}

# api -> services -> repositories -> db, plus one stray db -> api import.
LEAKY_APP = {
    "myapp/api/routes.py": "from myapp.services import users\nfrom myapp.services import orders\n",
    "myapp/api/deps.py": "",
    "myapp/services/users.py": "from myapp.repositories import user_repo\n",
    "myapp/services/orders.py": (
        "from myapp.repositories import order_repo\nfrom myapp.repositories import user_repo\n"
    ),
    "myapp/repositories/user_repo.py": "from myapp.db import session\n",
    "myapp/repositories/order_repo.py": "from myapp.db import session\nfrom myapp.db import models\n",
    "myapp/db/session.py": "",
    "myapp/db/models.py": "from myapp.api import deps\n",
}


def _infer(project: Path):
    return build_inferred_architecture(project, today=date(2026, 1, 1))


def _rule_names(inferred) -> dict[str, bool]:
    return {rule.name: rule.warn for rule in inferred.inference.rules}


def _run_check(project: Path) -> tuple[int, str]:
    result = CliRunner().invoke(cli, ["check", str(project), "--no-cache"])
    return result.exit_code, result.output


def _write_inferred(project: Path) -> None:
    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])
    assert result.exit_code == 0, result.output


# --- inference ---------------------------------------------------------------


def test_infers_layer_chain_from_downward_imports(tmp_path: Path) -> None:
    inferred = _infer(_project(tmp_path, LAYERED_APP))

    assert inferred.inference.scope == "myapp"
    assert inferred.inference.layers == [
        "myapp.api",
        "myapp.services",
        "myapp.repositories",
        "myapp.db",
    ]
    assert inferred.inference.layers_adjacent is True
    assert _rule_names(inferred) == {"layers-flow-downward": False, "no-import-cycles": False}
    assert "are_adjacent()" in inferred.content


def test_every_generated_rule_passes_on_the_current_code(tmp_path: Path) -> None:
    for name, files in {"layered": LAYERED_APP, "features": FEATURE_APP, "leaky": LEAKY_APP}.items():
        inferred = _infer(_project(tmp_path / name, files))
        blocking = [
            result.name
            for result in inferred.results
            if result.error is not None or (not result.passed and not result.warned)
        ]
        assert blocking == [], name


def test_generated_file_is_green_under_archetype_check(tmp_path: Path) -> None:
    project = _project(tmp_path, FEATURE_APP)
    _write_inferred(project)

    exit_code, output = _run_check(project)

    assert exit_code == 0, output
    assert "0 failed" in output.splitlines()[-1]


def test_generated_layers_rule_catches_new_upward_import(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)
    _write_inferred(project)

    (project / "myapp" / "db" / "session.py").write_text(
        "from myapp.services import users\n", encoding="utf-8"
    )
    exit_code, output = _run_check(project)

    assert exit_code == 1
    assert "layers-flow-downward" in output
    assert "myapp/db/session.py:1" in output


def test_infers_independent_feature_packages(tmp_path: Path) -> None:
    inferred = _infer(_project(tmp_path, FEATURE_APP))

    assert inferred.inference.independent == ["shop.billing", "shop.orders", "shop.shipping"]
    assert "independent(" in inferred.content


def test_generated_independence_rule_catches_new_cross_feature_import(tmp_path: Path) -> None:
    project = _project(tmp_path, FEATURE_APP)
    _write_inferred(project)

    (project / "shop" / "orders" / "cart.py").write_text(
        "from shop.core import money\nfrom shop.billing import invoices\n", encoding="utf-8"
    )
    exit_code, output = _run_check(project)

    assert exit_code == 1
    assert "independent-packages" in output


def test_shared_leaf_packages_are_not_declared_independent(tmp_path: Path) -> None:
    # core and config are imported by others but import nothing themselves:
    # they are shared utilities, not peers, so no independence rule is made.
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/api/routes.py": "from myapp.core import a\nfrom myapp.config import b\n",
                "myapp/core/a.py": "",
                "myapp/config/b.py": "",
            },
        )
    )

    assert inferred.inference.independent == []


def test_rare_upward_import_is_flagged_as_a_leak(tmp_path: Path) -> None:
    inferred = _infer(_project(tmp_path, LEAKY_APP))
    inference = inferred.inference

    assert inference.tangled == []
    assert [(leak.source, leak.target) for leak in inference.leaks] == [
        ("myapp.db", "myapp.api")
    ]
    assert inference.leaks[0].locations == ["myapp/db/models.py:1"]
    assert inference.layers == [
        "myapp.api",
        "myapp.services",
        "myapp.repositories",
        "myapp.db",
    ]
    # The full layering is a warning; everything below the reached layer is enforced.
    assert _rule_names(inferred) == {
        "layers-flow-downward": False,
        "all-layers-flow-downward": True,
        "no-import-cycles": False,
    }
    assert '"myapp.api",' not in inferred.content.split("all-layers-flow-downward")[0].split(
        "layers-flow-downward"
    )[1]
    assert "db -> api at myapp/db/models.py:1" in inferred.content


def test_cli_init_infer_shows_enforced_layers_after_a_leak(tmp_path: Path) -> None:
    project = _project(tmp_path, LEAKY_APP)

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])

    assert result.exit_code == 0
    assert "Layers" in result.output
    assert "api → services → repositories → db" in result.output
    enforced_line = next(line for line in result.output.splitlines() if "Enforced" in line)
    assert "services → repositories → db" in enforced_line


def test_cli_init_infer_shows_actual_enforced_layers_for_middle_leak(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        {
            **LEAKY_APP,
            "myapp/db/models.py": "from myapp.services import users\n",
        },
    )

    inferred = _infer(project)
    assert inferred.inference.enforced_layers == [
        "myapp.api",
        "myapp.repositories",
        "myapp.db",
    ]

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])
    assert result.exit_code == 0
    enforced_line = next(line for line in result.output.splitlines() if "Enforced" in line)
    assert "api → repositories → db" in enforced_line
    assert "services → repositories → db" not in enforced_line

def test_leak_between_non_chain_packages_gets_its_own_warning(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                **LAYERED_APP,
                "myapp/web/a.py": "from myapp.util import x\nfrom myapp.util import y\n",
                "myapp/web/b.py": "from myapp.util import z\n",
                "myapp/web/c.py": "from myapp.util import x\nfrom myapp.util import z\n",
                "myapp/util/x.py": "",
                "myapp/util/y.py": "",
                "myapp/util/z.py": "from myapp.web import b\n",
            },
        )
    )

    assert inferred.inference.layers[0] == "myapp.api"
    assert _rule_names(inferred)["util-must-not-import-web"] is True
    assert "closes a loop: web -> util -> web." in inferred.content
    assert "myapp/util/z.py:1" in inferred.content


def test_evenly_intertwined_packages_are_tangled_not_leaks(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/a/one.py": "from myapp.b import one\n",
                "myapp/a/two.py": "from myapp.b import two\n",
                "myapp/b/one.py": "from myapp.a import two\n",
                "myapp/b/two.py": "",
                "myapp/c/one.py": "from myapp.a import one\n",
            },
        )
    )

    assert inferred.inference.tangled == [["myapp.a", "myapp.b"]]
    assert inferred.inference.leaks == []
    assert "a <-> b" in inferred.content


def test_existing_cycles_become_a_warning_rule(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/core/a.py": "from myapp.core import b\n",
                "myapp/core/b.py": "from myapp.core import a\n",
                "myapp/api/c.py": "from myapp.core import a\n",
            },
        )
    )

    assert _rule_names(inferred)["no-import-cycles"] is True
    assert inferred.inference.cycles == [["myapp.core.a", "myapp.core.b", "myapp.core.a"]]
    assert "core.a -> core.b -> core.a" in inferred.content


def test_internal_package_used_only_by_its_parent_is_protected(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/auth/login.py": "from myapp.auth.internal import tokens\n",
                "myapp/auth/internal/tokens.py": "",
                "myapp/api/routes.py": "from myapp.auth import login\n",
            },
        )
    )

    assert inferred.inference.protected == [("myapp.auth.internal", "myapp.auth", False)]
    assert _rule_names(inferred)["protect-auth-internal"] is False
    assert 'module("myapp.auth.internal").only_imported_within("myapp.auth")' in inferred.content


def test_internal_package_already_imported_from_outside_is_a_warning(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/auth/internal/tokens.py": "",
                "myapp/api/routes.py": "from myapp.auth.internal import tokens\n",
            },
        )
    )

    assert inferred.inference.protected == [("myapp.auth.internal", "myapp.auth", True)]
    assert _rule_names(inferred)["protect-auth-internal"] is True


def test_private_package_used_only_by_its_parent_is_protected(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/billing/invoices.py": "from myapp.billing._engine import calc\n",
                "myapp/billing/_engine/calc.py": "",
                "myapp/api/routes.py": "from myapp.billing import invoices\n",
            },
        )
    )

    assert inferred.inference.protected == [("myapp.billing._engine", "myapp.billing", False)]


def test_rule_violated_only_by_tests_is_downgraded_with_its_location(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        {
            "myapp/auth/login.py": "from myapp.auth.internal import tokens\n",
            "myapp/auth/internal/tokens.py": "",
            "myapp/api/routes.py": "from myapp.auth import login\n",
            "tests/test_tokens.py": "from myapp.auth.internal import tokens\n",
            "pyproject.toml": '[tool.archetype]\npackages = ["myapp", "tests"]\n',
        },
    )

    inferred = _infer(project)

    assert _rule_names(inferred)["protect-auth-internal"] is True
    assert "tests/test_tokens.py:1" in inferred.content
    assert all(result.passed or result.warned for result in inferred.results)


def test_test_and_example_code_is_left_out_of_inference(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        {
            **LAYERED_APP,
            "tests/test_api.py": "from myapp.api import routes\n",
            "examples/demo/src/demo/app.py": "",
        },
    )

    inferred = _infer(project)

    assert inferred.inference.scope == "myapp"
    assert all(component.startswith("myapp.") for component in inferred.inference.components)


def test_nested_tests_folder_importing_upward_is_not_a_layer_leak(tmp_path: Path) -> None:
    # Some projects (Saleor, for one) keep a `tests/` folder inside each
    # package. Test modules there import upward all the time -- a db test
    # exercising the api -- and must not be counted as layer leaks.
    project = _project(
        tmp_path,
        {
            **LAYERED_APP,
            "myapp/db/tests/test_session.py": "from myapp.api import routes\n",
            "myapp/db/test_session.py": "from myapp.api import routes\n",
            "myapp/db/session_test.py": "from myapp.api import routes\n",
        },
    )

    inferred = _infer(project)
    inference = inferred.inference

    assert inference.layers == [
        "myapp.api",
        "myapp.services",
        "myapp.repositories",
        "myapp.db",
    ]
    assert inference.layer_leaks == []
    assert inference.leaks == []
    assert inference.components == [
        "myapp.api",
        "myapp.db",
        "myapp.repositories",
        "myapp.services",
    ]
    assert inference.module_count == 9
    assert "db -> api at" not in inferred.content


def test_loose_test_files_importing_an_internal_package_are_not_outsiders(
    tmp_path: Path,
) -> None:
    # Loose `test_*.py` / `*_test.py` files sit inside production packages, so
    # the directory exclusions alone do not leave them out of inference: they
    # would otherwise look like outside code importing an internal package.
    project = _project(
        tmp_path,
        {
            "myapp/auth/login.py": "from myapp.auth.internal import tokens\n",
            "myapp/auth/internal/tokens.py": "",
            "myapp/api/routes.py": "from myapp.auth import login\n",
            "myapp/api/test_routes.py": "from myapp.auth.internal import tokens\n",
            "myapp/api/routes_test.py": "from myapp.auth.internal import tokens\n",
        },
    )

    inferred = _infer(project)

    assert inferred.inference.protected == [("myapp.auth.internal", "myapp.auth", False)]


def test_src_layout_is_analyzed_from_src(tmp_path: Path) -> None:
    project = _project(tmp_path, {f"src/{path}": source for path, source in LAYERED_APP.items()})
    (project / "src" / "__init__.py").unlink(missing_ok=True)

    inferred = _infer(project)

    assert inferred.inference.scope == "myapp"
    assert inferred.inference.layers[0] == "myapp.api"


def test_packages_importing_the_root_package_are_not_declared_independent(
    tmp_path: Path,
) -> None:
    files = dict(FEATURE_APP)
    files["shop/orders/cart.py"] = "import shop\nfrom shop.core import money\n"
    inferred = _infer(_project(tmp_path, files))

    assert inferred.inference.facade_importers == ["shop.orders.cart"]
    assert "shop.orders" not in inferred.inference.independent
    assert "`import shop`" in inferred.content


def test_multiple_top_level_packages_become_components(tmp_path: Path) -> None:
    inferred = _infer(
        _project(
            tmp_path,
            {
                "web/views.py": "from domain import models\n",
                "worker/jobs.py": "from domain import models\n",
                "domain/models.py": "",
            },
        )
    )

    assert inferred.inference.scope == ""
    assert inferred.inference.independent == ["web", "worker"]
    assert "no_cycles()" in inferred.content


def test_output_is_deterministic(tmp_path: Path) -> None:
    project = _project(tmp_path, LEAKY_APP)

    assert _infer(project).content == _infer(project).content


def test_generated_source_is_valid_python_with_minimal_imports(tmp_path: Path) -> None:
    inferred = _infer(_project(tmp_path, LAYERED_APP))

    compile(inferred.content, "architecture.py", "exec")
    assert "from archetype import group, rule\n" in inferred.content
    assert "from archetype.rules import layers, no_cycles\n" in inferred.content


def test_inference_does_not_leak_registry_or_loaded_project_state(tmp_path: Path) -> None:
    import archetype.dsl.query as query_module
    from archetype.rule import registry

    before_rules = list(registry._entries)
    before_graph = query_module._current_graph

    _infer(_project(tmp_path, LAYERED_APP))

    assert list(registry._entries) == before_rules
    assert query_module._current_graph is before_graph


def test_infer_architecture_handles_an_empty_graph(tmp_path: Path) -> None:
    import networkx as nx

    inference = infer_architecture(nx.DiGraph(), tmp_path)

    assert inference.module_count == 0
    assert [rule.name for rule in inference.rules] == ["no-import-cycles"]


# --- CLI -----------------------------------------------------------------------


def test_cli_init_infer_writes_file_and_prints_summary(tmp_path: Path) -> None:
    project = _project(tmp_path, LEAKY_APP)

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])

    assert result.exit_code == 0, result.output
    assert "Analyzed myapp: 13 modules" in result.output
    assert "api → services → repositories → db" in result.output
    assert "Possible leaks" in result.output
    assert "Likely leaks" not in result.output
    assert "db → api (1×)" in result.output
    assert "3 rules, no failures today, 1 warning" in result.output
    assert (project / "architecture.py").is_file()


def test_cli_init_infer_dry_run_prints_without_writing(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)

    result = CliRunner().invoke(cli, ["init", str(project), "--infer", "--dry-run"])

    assert result.exit_code == 0
    assert result.output.startswith('"""Architecture rules for myapp')
    assert not (project / "architecture.py").exists()


def test_cli_init_dry_run_without_infer_prints_starter_file(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)

    result = CliRunner().invoke(cli, ["init", str(project), "--dry-run"])

    assert result.exit_code == 0
    assert "# Generated by archetype init" in result.output
    assert not (project / "architecture.py").exists()


def test_cli_init_infer_keeps_existing_file_when_declined(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)
    (project / "architecture.py").write_text("# mine\n", encoding="utf-8")

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"], input="n\n")

    assert result.exit_code == 0
    assert (project / "architecture.py").read_text(encoding="utf-8") == "# mine\n"
    assert "--infer --dry-run" in result.output


def test_cli_init_infer_overwrites_existing_file_when_confirmed(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)
    (project / "architecture.py").write_text("# mine\n", encoding="utf-8")

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"], input="y\n")

    assert result.exit_code == 0
    assert "layers-flow-downward" in (project / "architecture.py").read_text(encoding="utf-8")


def test_cli_init_infer_errors_on_project_without_python(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["init", str(tmp_path), "--infer"])

    assert result.exit_code == 1
    assert "no Python modules found" in result.output
    assert not (tmp_path / "architecture.py").exists()


def test_cli_init_without_infer_suggests_it(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)

    result = CliRunner().invoke(cli, ["init", str(project)])

    assert result.exit_code == 0
    assert "--infer" in result.output


# --- independent() rule -------------------------------------------------------


def test_independent_passes_when_packages_do_not_import_each_other(tmp_path: Path) -> None:
    load_project(_project(tmp_path, FEATURE_APP), no_cache=True)

    independent(["shop.billing", "shop.orders", "shop.shipping"])


def test_independent_reports_every_cross_import(tmp_path: Path) -> None:
    files = dict(FEATURE_APP)
    files["shop/orders/cart.py"] = "from shop.billing import invoices\n"
    files["shop/shipping/rates.py"] = "from shop.orders import cart\n"
    load_project(_project(tmp_path, files), no_cache=True)

    with pytest.raises(AssertionError) as excinfo:
        independent(["shop.billing", "shop.orders", "shop.shipping"])

    violations = excinfo.value.violations
    assert sorted(violation.module for violation in violations) == [
        "shop.orders.cart",
        "shop.shipping.rates",
    ]
    assert "'shop.orders.cart' in 'shop.orders' imports 'shop.billing.invoices'" in (
        violations[0].message + violations[1].message
    )


def test_independent_allows_imports_within_one_package(tmp_path: Path) -> None:
    files = dict(FEATURE_APP)
    files["shop/billing/tax.py"] = "from shop.billing import invoices\n"
    load_project(_project(tmp_path, files), no_cache=True)

    independent(["shop.billing", "shop.orders"])


def test_independent_needs_at_least_two_patterns(tmp_path: Path) -> None:
    load_project(_project(tmp_path, FEATURE_APP), no_cache=True)

    with pytest.raises(ValueError):
        independent(["shop.billing"])


# --- no_cycles() on heavily tangled graphs ------------------------------------


def test_no_cycles_stops_enumerating_on_a_heavily_tangled_graph(tmp_path: Path) -> None:
    # Ten modules that all import each other contain ~1.1 million cycles.
    names = [f"m{index}" for index in range(10)]
    files = {
        f"tangle/{name}.py": "".join(f"from tangle import {other}\n" for other in names if other != name)
        for name in names
    }
    load_project(_project(tmp_path, files), no_cache=True)

    started = time.perf_counter()
    with pytest.raises(AssertionError) as excinfo:
        no_cycles("tangle", report="cycles")
    elapsed = time.perf_counter() - started

    assert elapsed < 10
    # One group of ten modules: one short cycle for it, not a thousand chains
    # that all start at the same import.
    violations = excinfo.value.violations
    assert len(violations) == 1
    assert violations[0].message.count(" imports ") == 2
    assert f"More than {MAX_REPORTED_CYCLES} cycles" in excinfo.value.violation_context[0]
    assert "10 modules import each other" in excinfo.value.violation_context[1]


def test_no_cycles_reports_each_tangled_group_once(tmp_path: Path) -> None:
    files: dict[str, str] = {}
    for package, size in (("big", 9), ("small", 8)):
        names = [f"m{index}" for index in range(size)]
        for name in names:
            files[f"{package}/{name}.py"] = "".join(
                f"from {package} import {other}\n" for other in names if other != name
            )
    load_project(_project(tmp_path, files), no_cache=True)

    with pytest.raises(AssertionError) as excinfo:
        no_cycles()

    violations = excinfo.value.violations
    assert [violation.module.split(".")[0] for violation in violations] == ["big", "small"]
    assert str(excinfo.value) == "Detected 2 group(s) of modules that import each other in a cycle."


# --- cycles that close only through imports inside functions ------------------


def test_infer_says_when_a_cycle_closes_only_through_a_lazy_import(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        {
            "shop/orders.py": "from shop import shipping\n",
            "shop/shipping.py": "def weight():\n    from shop import orders\n",
            "shop/billing.py": "from shop import ledger\n",
            "shop/ledger.py": "from shop import billing\n",
        },
    )

    inference = infer_architecture(build_import_graph(project), project)

    assert len(inference.cycles) == 2
    assert inference.lazy_only_cycles == 1
    rule = next(rule for rule in inference.rules if rule.name == "no-import-cycles")
    text = "\n".join(rule.comment)
    assert "1 of them closes only through imports inside functions" in text


def test_build_import_graph_used_for_inference_matches_check(tmp_path: Path) -> None:
    project = _project(tmp_path, LAYERED_APP)
    graph = build_import_graph(project)

    inference = infer_architecture(graph, project)

    assert inference.module_count == len(
        [node for node in graph.nodes if node.startswith("myapp.") or node == "myapp"]
    )


# --- shared packages and implausible layer orders ----------------------------

SETTINGS_APP = {
    "myapp/api/routes.py": "from myapp.services import users\nfrom myapp import settings\n",
    "myapp/services/users.py": "from myapp.db import session\nfrom myapp import settings\n",
    "myapp/db/session.py": "from myapp import settings\n",
    # Django-style settings that import from the code below them.
    "myapp/settings.py": "from myapp.services import users\n",
}


def test_infer_leaves_settings_out_of_the_layer_order(tmp_path: Path) -> None:
    inferred = _infer(_project(tmp_path, SETTINGS_APP))
    inference = inferred.inference

    assert inference.shared == ["myapp.settings"]
    assert inference.layers == ["myapp.api", "myapp.services", "myapp.db"]
    assert inference.layer_leaks == []
    assert inference.leaks == []
    assert inference.tangled == []
    assert _rule_names(inferred)["layers-flow-downward"] is False
    assert "Shared packages (settings)" in inferred.content


def _many_upward_imports_app() -> dict[str, str]:
    files: dict[str, str] = {"myapp/high/m0.py": "", "myapp/low/y.py": ""}
    for index in range(40):
        files[f"myapp/high/m{index + 1}.py"] = "from myapp.mid import x\n"
        files[f"myapp/mid/x{index}.py"] = "from myapp.low import y\n"
    files["myapp/mid/x.py"] = ""
    for index in range(11):
        files[f"myapp/low/u{index}.py"] = "from myapp.high import m0\n"
    return files


def test_infer_does_not_propose_layers_with_many_upward_imports(tmp_path: Path) -> None:
    inferred = _infer(_project(tmp_path, _many_upward_imports_app()))
    inference = inferred.inference

    assert inference.layers == []
    assert inference.rejected_layers == ["myapp.high", "myapp.mid", "myapp.low"]
    assert inference.rejected_upward == 11
    assert not any(rule.group == "Layers" for rule in inference.rules)
    assert "No layer rule is proposed" in inferred.content
    assert "11 imports go upward" in inferred.content


def test_cli_init_infer_explains_rejected_layers(tmp_path: Path) -> None:
    project = _project(tmp_path, _many_upward_imports_app())

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])

    assert result.exit_code == 0, result.output
    assert "none proposed (11 imports go against the best order found)" in result.output


# --- possible leaks: evidence, not just the lightest edge of a loop ---------------
# Each case below reproduces a false positive from real projects (Poetry,
# Django, NetBox), next to the true positive that must survive.


def _leak_pairs(inferred) -> list[tuple[str, str]]:
    return [(leak.source, leak.target) for leak in inferred.inference.leaks]


def test_import_inside_a_function_is_not_reported_as_a_leak(tmp_path: Path) -> None:
    """Poetry: the CLI imports the installer lazily; that is deliberate."""
    inferred = _infer(
        _project(
            tmp_path,
            {
                **LEAKY_APP,
                "myapp/db/models.py": "def load():\n    from myapp.api import deps\n",
            },
        )
    )

    assert _leak_pairs(inferred) == []
    assert inferred.inference.leaks_set_aside == 1
    assert "must-not-import" not in inferred.content


def test_rare_import_against_an_equally_narrow_one_is_ambiguous(tmp_path: Path) -> None:
    """Poetry/Django: one import each way, or many modules importing one facade
    module, says nothing about which way the packages are meant to depend."""
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/apps/config.py": "from myapp.utils import loading\n",
                "myapp/apps/registry.py": "",
                "myapp/utils/loading.py": "",
                # four utils modules all import the one apps.registry module
                "myapp/utils/a.py": "from myapp.apps import registry\n",
                "myapp/utils/b.py": "from myapp.apps import registry\n",
                "myapp/utils/c.py": "from myapp.apps import registry\n",
                "myapp/utils/d.py": "from myapp.apps import registry\n",
            },
        )
    )

    assert _leak_pairs(inferred) == []
    assert inferred.inference.leaks_set_aside == 1


def test_loop_closed_only_through_another_cut_import_is_not_a_leak(tmp_path: Path) -> None:
    """Poetry: console -> publishing closed a loop only through utils -> console,
    itself the real leak. Only that one is reported."""
    inferred = _infer(
        _project(
            tmp_path,
            {
                "myapp/console/app.py": "from myapp.publishing import publisher\n",
                "myapp/console/errors.py": "",
                "myapp/publishing/publisher.py": (
                    "from myapp.utils import a\nfrom myapp.utils import b\n"
                    "from myapp.utils import c\n"
                ),
                "myapp/publishing/upload.py": (
                    "from myapp.utils import a\nfrom myapp.utils import b\n"
                    "from myapp.utils import c\n"
                ),
                "myapp/publishing/auth.py": (
                    "from myapp.utils import a\nfrom myapp.utils import b\n"
                    "from myapp.utils import c\n"
                ),
                "myapp/utils/a.py": "from myapp.console import errors\n",
                "myapp/utils/b.py": "",
                "myapp/utils/c.py": "",
            },
        )
    )

    assert ("myapp.console", "myapp.publishing") not in _leak_pairs(inferred)


def test_composition_module_importing_every_app_is_not_a_leak(tmp_path: Path) -> None:
    """NetBox: netbox/graphql/schema.py gathers every app's schema, and every app
    builds on the netbox package. The schema module wires the program together."""
    files: dict[str, str] = {
        "proj/core/schema.py": "".join(
            f"from proj.{app} import schema as {app}_schema\n"
            for app in ("billing", "orders", "shipping", "users")
        ),
    }
    for app in ("billing", "orders", "shipping", "users"):
        files[f"proj/{app}/schema.py"] = ""
        for index in range(4):
            files[f"proj/{app}/m{index}.py"] = (
                f"from proj.core import base{index}\n"
            )
    for index in range(4):
        files[f"proj/core/base{index}.py"] = ""

    inferred = _infer(_project(tmp_path, files))

    assert _leak_pairs(inferred) == []
    assert inferred.inference.leaks_set_aside >= 1


@pytest.mark.parametrize("entry_point", ["urls", "cli", "main", "management/commands/seed"])
def test_entry_point_import_is_not_a_leak(tmp_path: Path, entry_point: str) -> None:
    """Django's root urls.py and a CLI entry point import upward by design."""
    files = dict(LEAKY_APP)
    files["myapp/db/models.py"] = ""
    files[f"myapp/db/{entry_point}.py"] = "from myapp.api import deps\n"

    inferred = _infer(_project(tmp_path, files))

    assert _leak_pairs(inferred) == []


def test_genuine_inversion_is_still_reported(tmp_path: Path) -> None:
    """FastAPI RealWorld: a domain model imports the service layer, against a
    broad services -> models dependency. This must survive the filters."""
    inferred = _infer(
        _project(
            tmp_path,
            {
                "app/services/articles.py": (
                    "from app.models import article\nfrom app.models import comment\n"
                ),
                "app/services/users.py": "from app.models import user\nfrom app.models import profile\n",
                "app/services/security.py": "from app.models import user\nfrom app.models import token\n",
                "app/models/article.py": "",
                "app/models/comment.py": "",
                "app/models/profile.py": "",
                "app/models/token.py": "",
                "app/models/user.py": "from app.services import security\n",
            },
        )
    )

    assert _leak_pairs(inferred) == [("app.models", "app.services")]
    assert "may be an accident" in inferred.content
    assert "Most likely an accident" not in inferred.content


def test_mutual_candidates_are_both_set_aside(tmp_path: Path) -> None:
    """NetBox core <-> users: when both directions qualify, neither is evidence."""
    from archetype.infer import ComponentEdge, _classify_leaks

    graph = nx.DiGraph()
    rollup: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for source, target in (("a", "b"), ("b", "a")):
        pairs = [(f"p.{source}.m{index}", f"p.{target}.n{index}") for index in range(1)]
        rollup[(f"p.{source}", f"p.{target}")] = pairs
        graph.add_edges_from(pairs, kind="runtime")
    # A broad third route makes each direction look clearly established.
    for source, target in (("a", "c"), ("c", "b"), ("b", "c"), ("c", "a")):
        pairs = [(f"p.{source}.x{index}", f"p.{target}.y{index}") for index in range(9)]
        rollup[(f"p.{source}", f"p.{target}")] = pairs
        graph.add_edges_from(pairs, kind="runtime")
    layering = nx.DiGraph(list(rollup))
    edges = {key: ComponentEdge(key[0], key[1], len(pairs), []) for key, pairs in rollup.items()}

    kept = _classify_leaks(
        [("p.a", "p.b"), ("p.b", "p.a")], edges, layering, rollup, graph, "p"
    )

    assert kept == []


def test_cli_summary_says_how_many_loop_imports_were_set_aside(tmp_path: Path) -> None:
    project = _project(
        tmp_path,
        {**LEAKY_APP, "myapp/db/models.py": "def load():\n    from myapp.api import deps\n"},
    )

    result = CliRunner().invoke(cli, ["init", str(project), "--infer"])

    assert result.exit_code == 0, result.output
    assert "Possible leaks" not in result.output
    assert "1 more import closes a loop between packages but looks deliberate" in result.output

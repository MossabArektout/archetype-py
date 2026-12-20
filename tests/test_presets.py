"""Tests for archetype.presets: layered(), hexagonal() and django_apps()."""

from __future__ import annotations

from pathlib import Path

import pytest

import archetype
from archetype import group, use
from archetype.presets import Preset, django_apps, hexagonal, layered
from archetype.rule import RuleRegistry, using_registry


def _run(root: Path, preset: Preset, **kwargs) -> dict[str, archetype.RuleResult]:
    report = archetype.run(root, rules=preset, use_cache=False, **kwargs)
    return {result.name: result for result in report}


def _messages(result: archetype.RuleResult) -> list[str]:
    return [violation.message for violation in result.violations]


def _clean(result: archetype.RuleResult) -> bool:
    """Passed with nothing to warn about, such as a pattern that matched nothing."""
    return result.passed and not result.warned and result.error is None


# --------------------------------------------------------------------------
# Preset objects and use()
# --------------------------------------------------------------------------


def test_a_preset_lists_its_rules_by_name() -> None:
    preset = layered(["api", "db"], root="shop")

    assert preset.rule_names == [
        "layered-layers-point-down",
        "layered-no-import-cycles",
    ]
    assert len(preset) == 2
    assert [rule._rule_name for rule in preset] == preset.rule_names
    assert repr(preset) == (
        "Preset('layered', rules=['layered-layers-point-down', 'layered-no-import-cycles'])"
    )


def test_rules_describe_what_they_check() -> None:
    preset = layered(["api", "services", "db"], root="shop")

    assert preset.rules[0].__doc__ == (
        "A layer never imports a layer above it: shop.api -> shop.services -> shop.db."
    )
    assert preset.rules[0].__name__ == "layered_layers_point_down"


def test_building_a_preset_registers_nothing_until_use() -> None:
    registry = RuleRegistry()
    with using_registry(registry):
        preset = layered(["api", "db"], root="shop")
        assert registry.rules == []

        use(preset)

    assert [rule._rule_name for rule in registry.rules] == preset.rule_names


def test_use_is_safe_to_repeat_with_the_same_preset() -> None:
    registry = RuleRegistry()
    preset = layered(["api", "db"], root="shop")
    with using_registry(registry):
        use(preset)
        use(preset)

    assert len(registry.rules) == 2


def test_two_presets_of_one_kind_need_different_names() -> None:
    registry = RuleRegistry()
    with using_registry(registry):
        use(layered(["api", "db"], root="shop"))
        with pytest.raises(ValueError, match="already registered"):
            use(layered(["web", "db"], root="shop"))
        use(layered(["web", "db"], root="shop", name="web-layers"))

    assert "web-layers-layers-point-down" in [
        rule._rule_name for rule in registry.rules
    ]


def test_rules_join_the_group_block_the_preset_is_built_in() -> None:
    with group("Architecture"):
        preset = layered(["api", "db"], root="shop")

    assert {rule._group for rule in preset} == {"Architecture"}


def test_an_explicit_group_wins_over_the_block() -> None:
    with group("Architecture"):
        preset = layered(["api", "db"], root="shop", group="Layers")

    assert {rule._group for rule in preset} == {"Layers"}
    assert {rule._group for rule in layered(["api", "db"])} == {None}


def test_presets_work_from_architecture_py(tmp_path: Path, write_modules) -> None:
    write_modules(tmp_path, {"shop.api": "", "shop.db": "from shop import api\n"})
    (tmp_path / "architecture.py").write_text(
        "from archetype import use\n"
        "from archetype.presets import layered\n"
        "\n"
        'use(layered(["api", "db"], root="shop"))\n',
        encoding="utf-8",
    )

    report = archetype.run(tmp_path, use_cache=False)

    assert [result.name for result in report.failures] == ["layered-layers-point-down"]


def test_preset_rules_take_policies_by_name(tmp_path: Path, write_modules) -> None:
    write_modules(tmp_path, {"shop.api": "", "shop.db": "from shop import api\n"})

    results = _run(
        tmp_path,
        layered(["api", "db"], root="shop"),
        policies={"layered-layers-point-down": "warning"},
    )

    assert results["layered-layers-point-down"].warned


def test_a_rejected_preset_name_is_explained() -> None:
    with pytest.raises(ValueError, match="non-empty string"):
        layered(["api", "db"], name=" ")


# --------------------------------------------------------------------------
# layered()
# --------------------------------------------------------------------------


def _layered_project(root: Path, write_modules, *, db_source: str = "") -> Path:
    write_modules(
        root,
        {
            "shop.api": "from shop import services\n",
            "shop.services": "from shop import db\n",
            "shop.db": db_source,
        },
    )
    return root


def test_layered_passes_when_layers_point_down(tmp_path: Path, write_modules) -> None:
    root = _layered_project(tmp_path, write_modules)

    results = _run(root, layered(["api", "services", "db"], root="shop"))

    assert all(_clean(result) for result in results.values())


def test_layered_reports_an_upward_import(tmp_path: Path, write_modules) -> None:
    root = _layered_project(tmp_path, write_modules, db_source="import shop.services\n")

    results = _run(root, layered(["api", "services", "db"], root="shop"))

    point_down = results["layered-layers-point-down"]
    assert not point_down.passed
    assert [violation.module for violation in point_down.violations] == ["shop.db"]
    assert not results["layered-no-import-cycles"].passed


def test_layered_without_root_takes_full_patterns_and_skips_cycles(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            "shop.orders.views": "from shop.orders import models\n",
            "shop.orders.models": "from shop.orders import views\n",
        },
    )

    preset = layered(["shop.*.views", "shop.*.models"])
    results = _run(tmp_path, preset)

    assert preset.rule_names == ["layered-layers-point-down"]
    assert _messages(results["layered-layers-point-down"]) == [
        "Layering violation (upward dependency): lower layer 'shop.*.models' module "
        "'shop.orders.models' imports upper layer 'shop.*.views' module 'shop.orders.views'."
    ]


def test_layered_adjacent_reports_a_skipped_layer(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            "shop.api": "from shop import services, db\n",
            "shop.services": "from shop import db\n",
            "shop.db": "",
        },
    )

    preset = layered(["api", "services", "db"], root="shop", adjacent=True)
    results = _run(tmp_path, preset)

    assert preset.rule_names[0] == "layered-layers-are-adjacent"
    assert "skipped layer" in _messages(results["layered-layers-are-adjacent"])[0]


def test_layered_indirect_follows_chains_outside_the_layers(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            "shop.api": "",
            "shop.db": "from shop import utils\n",
            "shop.utils": "from shop import api\n",
        },
    )

    direct = _run(tmp_path, layered(["shop.api", "shop.db"]))
    chained = _run(tmp_path, layered(["shop.api", "shop.db"], indirect=True))

    assert direct["layered-layers-point-down"].passed
    assert not chained["layered-layers-point-down"].passed


def test_layered_warns_about_a_layer_that_matches_nothing(
    tmp_path: Path, write_modules
) -> None:
    root = _layered_project(tmp_path, write_modules)

    results = _run(root, layered(["api", "servcies", "db"], root="shop"))

    assert results["layered-layers-point-down"].warned


@pytest.mark.parametrize(
    ("kwargs", "error", "match"),
    [
        ({"layer_names": "api"}, TypeError, r"not a string: use \['api'\]"),
        ({"layer_names": ["api"]}, ValueError, "at least two layers"),
        ({"layer_names": ["api", "db", "api"]}, ValueError, "'api' more than once"),
        ({"layer_names": ["api", 3]}, TypeError, "got int"),
        ({"layer_names": ["api", "db."]}, ValueError, "cannot end with a dot"),
        (
            {"layer_names": ["api", "db"], "root": "shop.*"},
            ValueError,
            "without wildcards",
        ),
        (
            {"layer_names": ["api", "db"], "adjacent": True, "indirect": True},
            ValueError,
            "cannot combine adjacent=True with indirect=True",
        ),
    ],
)
def test_layered_rejects_bad_arguments_when_built(kwargs, error, match) -> None:
    with pytest.raises(error, match=match):
        layered(**kwargs)


# --------------------------------------------------------------------------
# hexagonal()
# --------------------------------------------------------------------------


_HEXAGON = {
    "app.domain.order": "",
    "app.application.ports": "from app.domain import order\n",
    "app.application.place_order": (
        "from app.application import ports\nfrom app.domain import order\n"
    ),
    "app.adapters.http": "from app.application import place_order\n",
    "app.adapters.db": "from app.application import ports\nimport sqlalchemy\n",
}


def _hexagon(**kwargs) -> Preset:
    return hexagonal(
        domain="domain",
        application="application",
        adapters="adapters",
        root="app",
        **kwargs,
    )


def test_hexagonal_names_its_rules() -> None:
    assert _hexagon(
        ports="application.ports", forbid_external_in_domain=["sqlalchemy"]
    ).rule_names == [
        "hexagonal-dependencies-point-inward",
        "hexagonal-domain-imports-only-domain",
        "hexagonal-domain-is-framework-free",
        "hexagonal-ports-depend-only-on-domain",
        "hexagonal-adapters-are-independent",
        "hexagonal-no-import-cycles",
    ]
    assert hexagonal(
        domain="app.domain",
        application="app.application",
        adapters="app.adapters",
        independent_adapters=False,
    ).rule_names == [
        "hexagonal-dependencies-point-inward",
        "hexagonal-domain-imports-only-domain",
    ]


def test_hexagonal_passes_on_a_clean_hexagon(tmp_path: Path, write_modules) -> None:
    write_modules(tmp_path, _HEXAGON)

    results = _run(
        tmp_path,
        _hexagon(ports="application.ports", forbid_external_in_domain=["sqlalchemy"]),
    )

    assert all(_clean(result) for result in results.values()), results


def test_hexagonal_reports_the_domain_importing_outward(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path, {**_HEXAGON, "app.domain.order": "from app.adapters import db\n"}
    )

    results = _run(tmp_path, _hexagon())

    assert not results["hexagonal-dependencies-point-inward"].passed
    assert not results["hexagonal-domain-imports-only-domain"].passed


def test_hexagonal_keeps_the_domain_off_the_rest_of_the_project(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {**_HEXAGON, "app.utils": "", "app.domain.order": "from app import utils\n"},
    )

    results = _run(tmp_path, _hexagon())

    assert results["hexagonal-dependencies-point-inward"].passed
    assert [
        v.target for v in results["hexagonal-domain-imports-only-domain"].violations
    ] == ["app.utils"]


def test_hexagonal_reports_every_forbidden_package_in_one_rule(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            **_HEXAGON,
            "app.domain.order": "import sqlalchemy.orm\nimport requests\nimport json\n",
        },
    )

    results = _run(
        tmp_path, _hexagon(forbid_external_in_domain=["sqlalchemy", "requests"])
    )

    framework_free = results["hexagonal-domain-is-framework-free"]
    assert sorted(v.target for v in framework_free.violations) == [
        "requests",
        "sqlalchemy.orm",
    ]


def test_hexagonal_ports_depend_only_on_the_domain(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            **_HEXAGON,
            "app.application.ports": "from app.application import place_order\n",
        },
    )

    results = _run(tmp_path, _hexagon(ports="application.ports"))

    assert [
        v.target for v in results["hexagonal-ports-depend-only-on-domain"].violations
    ] == ["app.application.place_order"]


def test_hexagonal_reports_adapters_importing_each_other(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path, {**_HEXAGON, "app.adapters.http": "from app.adapters import db\n"}
    )

    results = _run(tmp_path, _hexagon())

    assert [
        v.target for v in results["hexagonal-adapters-are-independent"].violations
    ] == ["app.adapters.db"]


@pytest.mark.parametrize(
    ("kwargs", "error", "match"),
    [
        ({"adapters": "domain"}, ValueError, "different packages"),
        ({"forbid_external_in_domain": "django"}, TypeError, r"use \['django'\]"),
        ({"ports": ""}, ValueError, "cannot be empty"),
        ({"domain": None}, TypeError, "domain must be a module pattern string"),
    ],
)
def test_hexagonal_rejects_bad_arguments_when_built(kwargs, error, match) -> None:
    arguments = {
        "domain": "domain",
        "application": "application",
        "adapters": "adapters",
    }
    with pytest.raises(error, match=match):
        hexagonal(**{**arguments, **kwargs})


# --------------------------------------------------------------------------
# django_apps()
# --------------------------------------------------------------------------


_DJANGO = {
    "mysite.settings": "",
    "mysite.urls": "from mysite.orders import views\nfrom mysite.billing import views\n",
    "mysite.config.celery": "from mysite.orders import tasks\n",
    "mysite.core.models": "",
    "mysite.orders.models": "from mysite.core import models\n",
    "mysite.orders.views": "from mysite.orders import models\n",
    "mysite.orders.tasks": "",
    "mysite.orders.api": "from mysite.orders import models\n",
    "mysite.billing.models": "from mysite.core import models\n",
    "mysite.billing.views": "from mysite.orders import api\n",
}


def test_django_apps_names_its_rules() -> None:
    assert django_apps("mysite").rule_names == [
        "django-apps-are-independent",
        "django-apps-no-import-cycles",
    ]
    assert django_apps("mysite", shared=["mysite.core"]).rule_names == [
        "django-apps-are-independent",
        "django-apps-shared-does-not-import-apps",
        "django-apps-no-import-cycles",
    ]


def test_django_apps_passes_when_apps_meet_only_through_shared_code(
    tmp_path: Path, write_modules
) -> None:
    write_modules(tmp_path, _DJANGO)

    results = _run(
        tmp_path,
        django_apps(
            "mysite",
            shared=["mysite.core", "mysite.orders.api"],
            exclude=["mysite.config"],
        ),
    )

    assert all(_clean(result) for result in results.values()), results


def test_django_apps_reports_one_app_importing_another(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {**_DJANGO, "mysite.billing.views": "from mysite.orders import models\n"},
    )

    results = _run(
        tmp_path,
        django_apps("mysite", shared=["mysite.core"], exclude=["mysite.config"]),
    )

    assert _messages(results["django-apps-are-independent"]) == [
        "App independence violation: 'mysite.billing.views' in app 'mysite.billing' "
        "imports 'mysite.orders.models' from app 'mysite.orders'."
    ]


def test_django_apps_treats_unlisted_packages_in_root_as_apps(
    tmp_path: Path, write_modules
) -> None:
    write_modules(tmp_path, _DJANGO)

    results = _run(
        tmp_path, django_apps("mysite", shared=["mysite.core", "mysite.orders.api"])
    )

    assert [v.module for v in results["django-apps-are-independent"].violations] == [
        "mysite.config.celery"
    ]


def test_django_apps_keeps_shared_code_free_of_apps(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {**_DJANGO, "mysite.core.models": "from mysite.billing import models\n"},
    )

    results = _run(
        tmp_path,
        django_apps(
            "mysite",
            shared=["mysite.core", "mysite.orders.api"],
            exclude=["mysite.config"],
        ),
    )

    assert results["django-apps-are-independent"].passed
    assert _messages(results["django-apps-shared-does-not-import-apps"]) == [
        "Shared module 'mysite.core.models' imports 'mysite.billing.models' from app "
        "'mysite.billing'; shared code must not depend on an app."
    ]


def test_django_apps_shared_code_outside_root_counts_too(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            **_DJANGO,
            "common.money": "from mysite.orders import models\n",
            "mysite.billing.models": "from common import money\n",
        },
    )

    results = _run(
        tmp_path,
        django_apps(
            "mysite",
            shared=["mysite.core", "mysite.orders.api", "common"],
            exclude=["mysite.config"],
        ),
    )

    assert results["django-apps-are-independent"].passed
    assert [
        v.module for v in results["django-apps-shared-does-not-import-apps"].violations
    ] == ["common.money"]


def test_django_apps_reports_cycles_under_root(tmp_path: Path, write_modules) -> None:
    write_modules(
        tmp_path,
        {**_DJANGO, "mysite.orders.models": "from mysite.orders import views\n"},
    )

    results = _run(
        tmp_path, django_apps("mysite", shared=["mysite.core", "mysite.orders.api"])
    )

    assert not results["django-apps-no-import-cycles"].passed


def test_django_apps_warns_about_a_shared_pattern_that_matches_nothing(
    tmp_path: Path, write_modules
) -> None:
    write_modules(tmp_path, _DJANGO)

    results = _run(
        tmp_path,
        django_apps(
            "mysite",
            shared=["mysite.core", "mysite.orders.api", "mysite.comon"],
            exclude=["mysite.config"],
        ),
    )

    assert results["django-apps-are-independent"].warned


@pytest.mark.parametrize(
    ("args", "kwargs", "error", "match"),
    [
        ((None,), {}, TypeError, "needs root"),
        (("mysite.*",), {}, ValueError, "without wildcards"),
        (("mysite",), {"shared": "mysite.core"}, TypeError, r"use \['mysite.core'\]"),
        (("mysite",), {"exclude": ["mysite..x"]}, ValueError, "consecutive dots"),
    ],
)
def test_django_apps_rejects_bad_arguments_when_built(
    args, kwargs, error, match
) -> None:
    with pytest.raises(error, match=match):
        django_apps(*args, **kwargs)


def test_django_apps_can_share_every_apps_models_with_a_wildcard(
    tmp_path: Path, write_modules
) -> None:
    write_modules(
        tmp_path,
        {
            "mysite.orders.models": "",
            "mysite.orders.views": "from mysite.orders import models\n",
            "mysite.billing.models": "from mysite.orders import models\n",
            "mysite.billing.views": "from mysite.orders import views\n",
            "mysite.shipping.models": "from mysite.billing import views\n",
        },
    )

    results = _run(tmp_path, django_apps("mysite", shared=["mysite.*.models"]))

    assert [
        (v.module, v.target) for v in results["django-apps-are-independent"].violations
    ] == [("mysite.billing.views", "mysite.orders.views")]
    assert [
        (v.module, v.target)
        for v in results["django-apps-shared-does-not-import-apps"].violations
    ] == [("mysite.shipping.models", "mysite.billing.views")]

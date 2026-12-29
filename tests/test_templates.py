"""Tests for the curated rule templates and the ``archetype add`` command."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

import archetype
from archetype import templates
from archetype.check import cli

# A small project per template that follows its layout. Every file maps to its
# source; packages get an empty __init__.py unless one is listed.
PROJECTS: dict[str, dict[str, str]] = {
    "django-best-practices": {
        "shop/orders/models.py": "from django.db import models\n",
        "shop/orders/selectors.py": "from shop.orders.models import Order\n",
        "shop/orders/services.py": (
            "from django.db import transaction\n"
            "from shop.orders import selectors\n"
            "from shop.orders.models import Order\n"
            "from shop.accounts.services import get_account\n"
        ),
        "shop/orders/serializers.py": "from shop.orders.models import Order\n",
        "shop/orders/views.py": (
            "from django.http import JsonResponse\n"
            "from shop.orders import selectors, serializers, services\n"
        ),
        "shop/orders/urls.py": "from shop.orders import views\n",
        "shop/orders/admin.py": "from shop.orders.models import Order\n",
        "shop/accounts/models.py": "from django.db import models\n",
        "shop/accounts/services.py": "from shop.accounts.models import Account\n",
        "shop/accounts/views.py": "from shop.accounts import services\n",
    },
    "fastapi-best-practices": {
        "app/main.py": "from fastapi import FastAPI\nfrom app.routers import orders\n",
        "app/dependencies.py": "from app.db.session import SessionLocal\n",
        "app/routers/orders.py": (
            "from fastapi import APIRouter\n"
            "from app.dependencies import get_db\n"
            "from app.schemas.order import OrderOut\n"
            "from app.services import orders\n"
        ),
        "app/schemas/order.py": "from pydantic import BaseModel\nfrom app.domain.order import Status\n",
        "app/services/orders.py": (
            "from app.domain.order import Order\nfrom app.repositories import orders\n"
        ),
        "app/repositories/orders.py": (
            "from sqlalchemy import select\n"
            "from app.domain.order import Order\n"
            "from app.models.order import OrderRow\n"
        ),
        "app/models/order.py": "from sqlalchemy.orm import Mapped\nfrom app.db.session import Base\n",
        "app/db/session.py": "from sqlalchemy import create_engine\nfrom app.core.config import settings\n",
        "app/core/config.py": "import os\n",
        "app/domain/order.py": "from dataclasses import dataclass\n",
    },
    "flask-best-practices": {
        "blog/__init__.py": (
            "from flask import Flask\n"
            "from blog.auth import bp as auth_bp\n"
            "from blog.posts import bp as posts_bp\n"
        ),
        "blog/extensions.py": "from flask_sqlalchemy import SQLAlchemy\n",
        "blog/models.py": "from blog.extensions import db\n",
        "blog/repositories.py": "from blog.extensions import db\nfrom blog.models import Post\n",
        "blog/services.py": "from blog import repositories\n",
        "blog/domain.py": "from dataclasses import dataclass\n",
        "blog/auth/__init__.py": (
            "from flask import Blueprint\nbp = Blueprint('auth', __name__)\nfrom blog.auth import routes\n"
        ),
        "blog/auth/routes.py": "from flask import request\nfrom blog import services\nfrom blog.auth import bp\n",
        "blog/posts/__init__.py": (
            "from flask import Blueprint\nbp = Blueprint('posts', __name__)\nfrom blog.posts import routes\n"
        ),
        "blog/posts/routes.py": "from flask import request\nfrom blog import services\nfrom blog.posts import bp\n",
    },
    "celery-best-practices": {
        "proj/celery.py": "from celery import Celery\n",
        "proj/domain.py": "from dataclasses import dataclass\n",
        "proj/orders/models.py": "from proj.domain import Money\n",
        "proj/orders/repositories.py": "from proj.orders import models\n",
        "proj/orders/selectors.py": "from proj.orders import models\n",
        "proj/orders/services.py": "from proj.orders import repositories, selectors\n",
        "proj/orders/tasks.py": "from proj.celery import app\nfrom proj.orders import services\n",
        "proj/orders/views.py": "from proj.orders import services, tasks\n",
    },
    "layered-architecture": {
        "app/api/routes.py": "from app.services import orders\n",
        "app/services/orders.py": "from app.domain import Order\nfrom app.repositories import orders\n",
        "app/repositories/orders.py": "from app.db import session\nfrom app.domain import Order\n",
        "app/db/session.py": "import sqlite3\n",
        "app/domain/__init__.py": "from dataclasses import dataclass\n",
        "app/utils.py": "import os\n",
        "app/settings.py": "import os\n",
    },
    "hexagonal-architecture": {
        "hex/main.py": "from hex.adapters.db import repo\nfrom hex.adapters.http import routes\n",
        "hex/config.py": "import os\n",
        "hex/domain/order.py": "from dataclasses import dataclass\n",
        "hex/domain/rules.py": "from decimal import Decimal\n",
        "hex/application/ports.py": "from typing import Protocol\nfrom hex.domain.order import Order\n",
        "hex/application/use_cases.py": (
            "from hex.application.ports import OrderRepository\nfrom hex.domain.order import Order\n"
        ),
        "hex/adapters/http/routes.py": "from hex.application import use_cases\n",
        "hex/adapters/db/repo.py": (
            "import sqlite3\n"
            "from hex.application.ports import OrderRepository\n"
            "from hex.domain.order import Order\n"
        ),
    },
    "clean-architecture": {
        "cl/settings.py": "import os\n",
        "cl/entities/order.py": "from dataclasses import dataclass\n",
        "cl/entities/money.py": "from decimal import Decimal\n",
        "cl/use_cases/place_order.py": "from cl.entities.order import Order\n",
        "cl/interface_adapters/controllers.py": "from cl.use_cases import place_order\n",
        "cl/frameworks/web.py": "from flask import Flask\nfrom cl.interface_adapters import controllers\n",
    },
}

# One import that breaks each rule of each template: (file, line to append).
VIOLATIONS: dict[str, dict[str, tuple[str, str]]] = {
    "django-best-practices": {
        "django-layers-point-down": ("shop/accounts/models.py", "from shop.orders import services"),
        "django-urls-only-route": ("shop/orders/urls.py", "from shop.orders import services"),
        "django-views-do-not-build-queries": ("shop/orders/views.py", "from django.db.models import Q"),
        "django-business-logic-is-http-free": ("shop/orders/services.py", "from django.http import Http404"),
        "django-apps-do-not-reach-into-other-apps": (
            "shop/accounts/views.py",
            "from shop.orders import views",
        ),
        "django-no-import-cycles": ("shop/accounts/services.py", "from shop.orders import services"),
    },
    "fastapi-best-practices": {
        "fastapi-layers-point-down": ("app/repositories/orders.py", "from app.services import orders"),
        "fastapi-routers-do-not-touch-persistence": (
            "app/routers/orders.py",
            "from app.repositories import orders",
        ),
        "fastapi-services-are-http-free": ("app/services/orders.py", "from fastapi import HTTPException"),
        "fastapi-schemas-stay-plain": ("app/schemas/order.py", "from app.services import orders"),
        "fastapi-domain-is-framework-free": ("app/domain/order.py", "import sqlalchemy"),
        "fastapi-no-import-cycles": ("app/core/config.py", "from app.db import session"),
    },
    "flask-best-practices": {
        "flask-layers-point-down": ("blog/models.py", "from blog import services"),
        "flask-routes-go-through-services": ("blog/posts/routes.py", "from blog.models import Post"),
        "flask-services-work-outside-requests": ("blog/services.py", "from flask import request"),
        "flask-blueprints-keep-their-routes-private": (
            "blog/posts/routes.py",
            "from blog.auth import routes",
        ),
        "flask-no-import-cycles": ("blog/posts/routes.py", "from blog import create_app"),
    },
    "celery-best-practices": {
        "celery-tasks-delegate-to-services": ("proj/orders/tasks.py", "from proj.orders import repositories"),
        "celery-lower-layers-do-not-enqueue-tasks": ("proj/orders/models.py", "from proj.orders import tasks"),
        "celery-stays-in-tasks": ("proj/orders/services.py", "from celery import shared_task"),
    },
    "layered-architecture": {
        "layered-layers-point-down": ("app/repositories/orders.py", "from app.services import orders"),
        "layered-api-goes-through-services": ("app/api/routes.py", "from app.db import session"),
        "layered-domain-depends-on-nothing": ("app/domain/__init__.py", "from app import utils"),
        "layered-no-import-cycles": ("app/utils.py", "from app import settings\n"),
    },
    "hexagonal-architecture": {
        "hexagonal-dependencies-point-inward": (
            "hex/application/use_cases.py",
            "from hex.adapters.db import repo",
        ),
        "hexagonal-domain-depends-on-nothing": ("hex/domain/order.py", "import requests"),
        "hexagonal-application-depends-only-on-domain": (
            "hex/application/use_cases.py",
            "from hex import config",
        ),
        "hexagonal-ports-depend-only-on-domain": (
            "hex/application/ports.py",
            "from hex.application import use_cases",
        ),
        "hexagonal-adapters-are-independent": ("hex/adapters/db/repo.py", "from hex.adapters.http import routes"),
        "hexagonal-no-import-cycles": ("hex/domain/order.py", "from hex.domain import rules"),
    },
    "clean-architecture": {
        "clean-dependencies-point-inward": (
            "cl/interface_adapters/controllers.py",
            "from cl.frameworks import web",
        ),
        "clean-entities-depend-on-nothing": ("cl/entities/order.py", "import attrs"),
        "clean-use-cases-depend-only-on-entities": ("cl/use_cases/place_order.py", "from cl import settings"),
        "clean-use-cases-are-framework-free": ("cl/use_cases/place_order.py", "import flask"),
        "clean-no-import-cycles": ("cl/entities/order.py", "from cl.entities import money"),
    },
}

# Second half of the cycle some violations above need.
CYCLE_PARTNERS: dict[str, tuple[str, str]] = {
    "layered-no-import-cycles": ("app/settings.py", "from app import utils"),
    "hexagonal-no-import-cycles": ("hex/domain/rules.py", "from hex.domain import order"),
    "clean-no-import-cycles": ("cl/entities/money.py", "from cl.entities import order"),
}

PACKAGES = {name: next(iter(files)).split("/", 1)[0] for name, files in PROJECTS.items()}


def _write_project(root: Path, files: dict[str, str]) -> None:
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        package = path.parent
        while package != root:
            init = package / "__init__.py"
            if not init.exists():
                init.write_text("", encoding="utf-8")
            package = package.parent


def _append(root: Path, relative: str, line: str) -> None:
    path = root / relative
    path.write_text(path.read_text(encoding="utf-8") + line.rstrip("\n") + "\n", encoding="utf-8")


def _install(root: Path, name: str, *extra: str) -> None:
    result = CliRunner().invoke(cli, ["add", name, str(root), *extra], catch_exceptions=False)
    assert result.exit_code == 0, result.output


def _template_results(root: Path, name: str) -> dict[str, archetype.RuleResult]:
    report = archetype.run(root, use_cache=False, config=False)
    prefix = name.split("-", 1)[0] + "-"
    return {result.name: result for result in report.results if result.name.startswith(prefix)}


# --- Catalog -------------------------------------------------------------------


def test_catalog_has_the_seven_curated_templates() -> None:
    assert [template.name for template in templates.TEMPLATES] == [
        "django-best-practices",
        "fastapi-best-practices",
        "flask-best-practices",
        "celery-best-practices",
        "layered-architecture",
        "hexagonal-architecture",
        "clean-architecture",
    ]


def test_every_template_has_a_fixture_and_a_violation_for_each_rule() -> None:
    for template in templates.TEMPLATES:
        assert set(VIOLATIONS[template.name]) == {rule.name for rule in template.rules()}


@pytest.mark.parametrize("template", templates.TEMPLATES, ids=lambda template: template.name)
def test_template_source_is_well_formed(template: templates.Template) -> None:
    tree = ast.parse(template.source)
    rules = template.rules()
    prefix = template.name.split("-", 1)[0]

    assert rules, "a template must define rules"
    assert len({rule.name for rule in rules}) == len(rules)
    for rule in rules:
        assert rule.name.startswith(f"{prefix}-"), rule.name
        assert rule.description, f"{rule.name} needs a docstring: --info shows it"
    for function in templates._top_level_functions(tree):
        assert function.startswith(f"{prefix}_"), function
    # Installed blocks sit inside any user file, so a template must not
    # rely on a module docstring or module-level names of its own.
    assert ast.get_docstring(tree) is None
    assert not [node for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))]


def test_rule_and_function_names_are_unique_across_templates() -> None:
    rule_names = [rule.name for template in templates.TEMPLATES for rule in template.rules()]
    functions = [
        name
        for template in templates.TEMPLATES
        for name in templates._top_level_functions(ast.parse(template.source))
    ]
    assert len(rule_names) == len(set(rule_names))
    assert len(functions) == len(set(functions))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("django-best-practices", "django-best-practices"),
        ("django", "django-best-practices"),
        ("  Celery ", "celery-best-practices"),
        ("ports-and-adapters", "hexagonal-architecture"),
        ("clean", "clean-architecture"),
    ],
)
def test_get_template_accepts_names_and_aliases(name: str, expected: str) -> None:
    assert templates.get_template(name).name == expected


def test_unknown_template_suggests_close_names() -> None:
    with pytest.raises(templates.UnknownTemplateError) as excinfo:
        templates.get_template("djnago")
    assert "django" in excinfo.value.suggestions
    assert "Did you mean" in str(excinfo.value)


# --- Rendering -----------------------------------------------------------------


def test_render_without_graph_renames_the_package_and_keeps_every_pattern() -> None:
    template = templates.get_template("layered")
    rendered = templates.render_template(template, "acme.billing")

    assert '"acme.billing.services",' in rendered.content
    assert re.search(r"\bmyapp\b", rendered.content) is None
    assert rendered.commented_out == []
    assert templates.MISSING_MARK not in rendered.content


@pytest.mark.parametrize("package", ["my-app", "1app", "app.", ""])
def test_render_rejects_invalid_package_names(package: str) -> None:
    with pytest.raises(templates.TemplateError, match="not a valid package name"):
        templates.render_template(templates.get_template("layered"), package)


def test_render_comments_out_patterns_that_match_nothing(tmp_path: Path) -> None:
    _write_project(tmp_path, {"app/api/routes.py": "from app.services import orders\n", "app/services/orders.py": ""})
    graph, _ = templates.load_graph(tmp_path)

    rendered = templates.render_template(templates.get_template("layered"), "app", graph)

    assert rendered.commented_out == ["app.repositories", "app.db", "app.domain"]
    assert '                "app.services",\n' in rendered.content
    assert f'# "app.repositories",  {templates.MISSING_MARK}' in rendered.content
    assert "match no module today" in rendered.block
    # Commenting out never changes what the remaining code means.
    ast.parse(rendered.content)


# --- Rules with nothing to check (#217) -------------------------------------------


# These look at the whole package, so they check something in any project.
WHOLE_PACKAGE_RULES = {
    rule.name
    for template in templates.TEMPLATES
    for rule in template.rules()
    if rule.name.endswith("-no-import-cycles")
}


def test_cli_rules_with_nothing_to_check_do_not_pass(tmp_path: Path) -> None:
    """The project from the issue: no Django code at all."""
    _write_project(tmp_path, {"myapp/main.py": "x = 1\n"})

    added = CliRunner().invoke(cli, ["add", "django-best-practices", str(tmp_path)])
    checked = CliRunner().invoke(cli, ["check", str(tmp_path), "--no-cache"])

    assert added.exit_code == 0, added.output
    assert "with django-best-practices: 1 rule for package myapp." in added.output
    assert "Commented out 5 rules" in added.output
    assert "Checked against your code: 1 passing, 0 failing." in added.output
    assert checked.exit_code == 0, checked.output
    assert "Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules." in checked.output
    for name in (
        "django-layers-point-down",
        "django-urls-only-route",
        "django-views-do-not-build-queries",
        "django-business-logic-is-http-free",
        "django-apps-do-not-reach-into-other-apps",
    ):
        assert f"  {name}\n" in added.output
        assert name not in checked.output


@pytest.mark.parametrize("template", templates.TEMPLATES, ids=lambda template: template.name)
def test_no_template_rule_passes_without_its_modules(
    tmp_path: Path, template: templates.Template
) -> None:
    _write_project(tmp_path, {"myapp/main.py": "import os\n"})
    graph, analysis_root = templates.load_graph(tmp_path)
    rendered = templates.render_template(template, "myapp", graph)

    results = templates.check_rendered(
        rendered, graph, analysis_root=analysis_root, project_root=tmp_path
    )

    for result in results:
        assert result.error is None, (result.name, result.error)
        assert not result.violations, result.name
    passing = {result.name for result in results if result.passed and not result.warned}
    assert passing <= WHOLE_PACKAGE_RULES
    # Every rule is either active or reported as commented out.
    assert {result.name for result in results} | set(rendered.commented_out_rules) == {
        rule.name for rule in template.rules()
    }


@pytest.mark.parametrize(
    ("name", "files", "rule_name", "commented_out"),
    [
        # Only one of two nested lists is empty: the loop body still never runs.
        ("fastapi", {"app/models.py": ""}, "fastapi-routers-do-not-touch-persistence", True),
        ("fastapi", {"app/services.py": ""}, "fastapi-services-are-http-free", True),
        ("fastapi", {"app/domain.py": ""}, "fastapi-schemas-stay-plain", True),
        # One layer has no other layer to be ordered against.
        ("layered", {"app/services.py": ""}, "layered-layers-point-down", True),
        ("layered", {"app/services.py": "", "app/db.py": ""}, "layered-layers-point-down", False),
        # The inner list is empty, but the rule checks the domain before it.
        ("fastapi", {"app/domain.py": ""}, "fastapi-domain-is-framework-free", False),
        # One blueprint today; the rule picks up the next one by itself.
        ("flask", {"app/blog/routes.py": ""}, "flask-blueprints-keep-their-routes-private", False),
        # Written as code: active as soon as one app has a private module.
        ("django", {"app/orders/admin.py": ""}, "django-apps-do-not-reach-into-other-apps", False),
        ("django", {"app/orders/models.py": ""}, "django-apps-do-not-reach-into-other-apps", True),
        # Not inside an app, so it is nobody's private module.
        ("django", {"app/views.py": ""}, "django-apps-do-not-reach-into-other-apps", True),
    ],
)
def test_render_comments_out_only_rules_with_nothing_to_check(
    tmp_path: Path, name: str, files: dict[str, str], rule_name: str, commented_out: bool
) -> None:
    _write_project(tmp_path, {"app/main.py": "", **files})
    graph, _ = templates.load_graph(tmp_path)

    rendered = templates.render_template(templates.get_template(name), "app", graph)

    active = {rule.name for rule in templates.defined_rules(rendered.content)}
    assert (rule_name in rendered.commented_out_rules) is commented_out
    assert (rule_name in active) is not commented_out


def test_django_private_modules_match_the_ones_add_looks_for() -> None:
    """The rule's own list and ``Template.needs`` must not drift apart."""
    template = templates.get_template("django")
    found = re.search(r"private = (\{[^}]+\})", template.source)
    assert found is not None
    private = ast.literal_eval(found.group(1))

    needs = dict(template.needs)["django-apps-do-not-reach-into-other-apps"]

    assert set(needs) == {f"myapp.*.{module}.**" for module in private}


@pytest.mark.parametrize("template", templates.TEMPLATES, ids=lambda template: template.name)
def test_needs_name_rules_of_the_template(template: templates.Template) -> None:
    assert {name for name, _ in template.needs} <= {rule.name for rule in template.rules()}


def test_commented_out_rules_can_be_uncommented(tmp_path: Path) -> None:
    _write_project(tmp_path, {"myapp/main.py": ""})
    graph, _ = templates.load_graph(tmp_path)
    template = templates.get_template("django")
    rendered = templates.render_template(template, "myapp", graph)

    start = rendered.content.index('# with group("Django"):')
    middle = rendered.content.index('with group("Django apps"):')
    # The first group is commented out whole, the second only one rule of it.
    first = re.sub(r"^# ", "", rendered.content[start:middle], flags=re.MULTILINE)
    second = re.sub(r"^    # ", "    ", rendered.content[middle:], flags=re.MULTILINE)
    restored = rendered.content[:start] + first + second

    assert templates.defined_rules(restored) == template.rules()


def test_cli_template_with_no_rule_left_says_so(tmp_path: Path) -> None:
    _write_project(tmp_path, {"myapp/main.py": ""})

    result = CliRunner().invoke(cli, ["add", "celery", str(tmp_path), "--package", "myapp"])

    assert result.exit_code == 0, result.output
    assert "0 rules for package myapp." in result.output
    assert "nothing to enforce yet" in result.output
    assert "passing" not in result.output


def test_cli_keep_missing_keeps_every_rule(tmp_path: Path) -> None:
    _write_project(tmp_path, {"myapp/main.py": ""})

    _install(tmp_path, "django", "--keep-missing")

    text = (tmp_path / "architecture.py").read_text(encoding="utf-8")
    assert templates.defined_rules(text) == templates.get_template("django").rules()
    assert templates.MISSING_MARK not in text


# --- Each template against a real project -----------------------------------------


@pytest.mark.parametrize("name", list(PROJECTS))
def test_template_passes_on_a_project_that_follows_it(tmp_path: Path, name: str) -> None:
    _write_project(tmp_path, PROJECTS[name])
    _install(tmp_path, name)

    results = _template_results(tmp_path, name)

    assert set(results) == set(VIOLATIONS[name])
    for result in results.values():
        assert result.passed, (result.name, result.violations, result.violation_context)
        assert not result.warned, (result.name, result.violation_context)


@pytest.mark.parametrize(
    ("name", "rule_name"),
    [(name, rule_name) for name, rules in VIOLATIONS.items() for rule_name in rules],
)
def test_template_rule_catches_its_violation(tmp_path: Path, name: str, rule_name: str) -> None:
    _write_project(tmp_path, PROJECTS[name])
    _install(tmp_path, name)
    _append(tmp_path, *VIOLATIONS[name][rule_name])
    if rule_name in CYCLE_PARTNERS:
        _append(tmp_path, *CYCLE_PARTNERS[rule_name])

    result = _template_results(tmp_path, name)[rule_name]

    assert not result.passed and not result.warned, result.violation_context
    assert result.error is None, result.error
    assert result.violations


def test_django_template_installs_cleanly_on_the_django_example(tmp_path: Path) -> None:
    import shutil

    example = Path(__file__).resolve().parent.parent / "examples" / "django"
    shutil.copytree(example, tmp_path / "django", ignore=shutil.ignore_patterns("__pycache__"))
    root = tmp_path / "django"
    _install(root, "django")

    report = archetype.run(root, use_cache=False)

    assert report.passed, [result.name for result in report.failures]
    assert not report.warnings, [result.name for result in report.warnings]
    assert any(result.name == "django-apps-do-not-reach-into-other-apps" for result in report.results)


# --- Installing into architecture.py -----------------------------------------------


def _rendered(name: str = "layered", package: str = "app") -> templates.RenderedTemplate:
    return templates.render_template(templates.get_template(name), package)


def test_install_creates_a_new_architecture_file(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"

    assert templates.install(target, _rendered()) == "created"

    text = target.read_text(encoding="utf-8")
    assert text.startswith(templates.NEW_FILE_HEADER)
    assert templates.installed_templates(text) == ["layered-architecture"]
    ast.parse(text)


def test_install_appends_after_existing_rules_without_changing_them(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    original = 'from archetype import imports, rule\n\n@rule("mine")\ndef mine() -> None:\n    pass\n'
    target.write_text(original, encoding="utf-8")

    assert templates.install(target, _rendered()) == "appended"

    text = target.read_text(encoding="utf-8")
    assert text.startswith(original.rstrip("\n") + "\n\n\n")
    assert text.endswith(templates.end_marker("layered-architecture") + "\n")


def test_install_twice_raises_and_leaves_the_file_unchanged(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    templates.install(target, _rendered())
    before = target.read_bytes()

    with pytest.raises(templates.TemplateAlreadyInstalledError):
        templates.install(target, _rendered())
    assert target.read_bytes() == before


def test_force_replaces_only_the_template_block(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    target.write_text('"""Mine."""\n# before\n', encoding="utf-8")
    templates.install(target, _rendered(package="old"))
    target.write_text(target.read_text(encoding="utf-8") + "\n# after\n", encoding="utf-8")

    assert templates.install(target, _rendered(package="new"), force=True) == "replaced"

    text = target.read_text(encoding="utf-8")
    assert text.startswith('"""Mine."""\n# before\n')
    assert text.endswith("\n# after\n")
    assert '"new.services"' in text and '"old.services"' not in text
    assert text.count(templates.begin_marker("layered-architecture")) == 1


def test_two_templates_install_side_by_side(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    templates.install(target, _rendered("django", "shop"))
    templates.install(target, _rendered("celery", "shop"))

    text = target.read_text(encoding="utf-8")
    assert templates.installed_templates(text) == ["django-best-practices", "celery-best-practices"]


def test_conflicting_rule_name_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    original = (
        'from archetype import rule\n\n@rule("layered-no-import-cycles")\n'
        "def my_cycles() -> None:\n    pass\n"
    )
    target.write_text(original, encoding="utf-8")

    with pytest.raises(templates.RuleNameConflictError) as excinfo:
        templates.install(target, _rendered())
    assert excinfo.value.names == ["rule 'layered-no-import-cycles'"]
    assert target.read_text(encoding="utf-8") == original


def test_conflicting_function_name_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    target.write_text("def layered_no_import_cycles() -> None:\n    pass\n", encoding="utf-8")

    with pytest.raises(templates.RuleNameConflictError, match="function 'layered_no_import_cycles'"):
        templates.install(target, _rendered())


def test_unparsable_architecture_file_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    target.write_text("def broken(:\n", encoding="utf-8")

    with pytest.raises(templates.InvalidArchitectureFileError, match="line 1"):
        templates.install(target, _rendered())
    assert target.read_text(encoding="utf-8") == "def broken(:\n"


def test_install_keeps_windows_line_endings(tmp_path: Path) -> None:
    target = tmp_path / "architecture.py"
    target.write_bytes(b"# mine\r\nimport os\r\n")

    templates.install(target, _rendered())

    raw = target.read_bytes()
    assert raw.startswith(b"# mine\r\nimport os\r\n")
    assert b"\n" not in raw.replace(b"\r\n", b"")


# --- CLI -----------------------------------------------------------------------------


def test_cli_lists_add_in_top_level_help() -> None:
    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert re.search(r"^\s+add\s+Add a curated rule set", result.output, re.MULTILINE)


def test_cli_add_help_shows_examples() -> None:
    result = CliRunner().invoke(cli, ["add", "--help"])
    assert result.exit_code == 0
    for option in ("--list", "--info", "--package", "--dry-run", "--force", "--keep-missing"):
        assert option in result.output
    assert "archetype add django-best-practices --info" in result.output


def test_cli_list_shows_every_template() -> None:
    result = CliRunner().invoke(cli, ["add", "--list"])
    assert result.exit_code == 0
    for template in templates.TEMPLATES:
        assert f"  {template.name} " in result.output
    assert "archetype add TEMPLATE --info" in result.output


def test_cli_without_template_is_a_usage_error() -> None:
    result = CliRunner().invoke(cli, ["add"])
    assert result.exit_code == 2
    assert "Missing TEMPLATE" in result.output
    assert "django-best-practices" in result.output


def test_cli_unknown_template_fails_with_a_suggestion(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["add", "fastpai", str(tmp_path)])
    assert result.exit_code == 1
    assert "unknown template 'fastpai'" in result.output
    assert "fastapi" in result.output
    assert "archetype add --list" in result.output
    assert not (tmp_path / "architecture.py").exists()


def test_cli_info_describes_layout_and_rules_without_writing(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["add", "hexagonal", str(tmp_path), "--info"])

    assert result.exit_code == 0
    assert result.output.startswith("hexagonal-architecture\nAliases: hexagonal, ports-and-adapters\n")
    assert "adapters/" in result.output
    for rule in templates.get_template("hexagonal").rules():
        assert f"  {rule.name}\n      {rule.description}" in result.output
    assert not (tmp_path / "architecture.py").exists()


def test_cli_dry_run_prints_the_block_and_writes_nothing(tmp_path: Path) -> None:
    _write_project(tmp_path, PROJECTS["layered-architecture"])

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path), "--dry-run"])

    assert result.exit_code == 0
    assert result.output.startswith(templates.begin_marker("layered-architecture"))
    assert '"app.repositories",' in result.output
    assert not (tmp_path / "architecture.py").exists()


def test_cli_install_reports_what_it_added(tmp_path: Path) -> None:
    _write_project(tmp_path, {"app/api/routes.py": "from app.services import orders\n", "app/services/orders.py": ""})

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "architecture.py with layered-architecture: 2 rules for package app." in result.output
    assert "Commented out 3 patterns" in result.output
    assert "  app.repositories\n" in result.output
    assert "Commented out 2 rules" in result.output
    assert "  layered-api-goes-through-services\n" in result.output
    assert "  layered-domain-depends-on-nothing\n" in result.output
    assert "Checked against your code: 2 passing, 0 failing." in result.output
    assert (tmp_path / "architecture.py").is_file()


def test_cli_install_reports_failing_rules(tmp_path: Path) -> None:
    _write_project(tmp_path, PROJECTS["layered-architecture"])
    _append(tmp_path, "app/api/routes.py", "from app.db import session")

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "3 passing, 1 failing." in result.output
    assert "  failing: layered-api-goes-through-services (1 violation)" in result.output
    # `archetype check` agrees with the summary.
    check = CliRunner().invoke(cli, ["check", str(tmp_path), "--no-cache"])
    assert check.exit_code == 1
    assert "layered-api-goes-through-services" in check.output


def test_cli_keep_missing_keeps_every_pattern(tmp_path: Path) -> None:
    _write_project(tmp_path, {"app/services/orders.py": ""})

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path), "--keep-missing", "--dry-run"])

    assert result.exit_code == 0
    assert templates.MISSING_MARK not in result.output
    assert '"app.repositories",' in result.output


def test_cli_second_install_changes_nothing(tmp_path: Path) -> None:
    _write_project(tmp_path, PROJECTS["layered-architecture"])
    _install(tmp_path, "layered")
    before = (tmp_path / "architecture.py").read_bytes()

    result = CliRunner().invoke(cli, ["add", "layered-architecture", str(tmp_path)])

    assert result.exit_code == 0
    assert "already installed" in result.output
    assert "--force" in result.output
    assert (tmp_path / "architecture.py").read_bytes() == before


def test_cli_force_reinstalls(tmp_path: Path) -> None:
    _write_project(tmp_path, PROJECTS["layered-architecture"])
    _install(tmp_path, "layered")

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path), "--force"])

    assert result.exit_code == 0
    assert "Replaced the layered-architecture block" in result.output


def test_cli_appends_to_existing_rules_and_both_run(tmp_path: Path) -> None:
    _write_project(tmp_path, PROJECTS["layered-architecture"])
    (tmp_path / "architecture.py").write_text(
        'from archetype import imports, rule\n\n\n@rule("my-own-rule")\n'
        "def my_own_rule() -> None:\n"
        '    imports("app.api").must_not_import("app.domain")\n',
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path)])

    assert result.exit_code == 0
    assert "after your existing rules" in result.output
    names = {result.name for result in archetype.run(tmp_path, use_cache=False).results}
    assert {"my-own-rule", "layered-layers-point-down"} <= names


def test_cli_refuses_conflicting_names(tmp_path: Path) -> None:
    _write_project(tmp_path, PROJECTS["layered-architecture"])
    original = 'from archetype import rule\n\n@rule("layered-layers-point-down")\ndef x() -> None:\n    pass\n'
    (tmp_path / "architecture.py").write_text(original, encoding="utf-8")

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path)])

    assert result.exit_code == 1
    assert "already defines rule 'layered-layers-point-down'" in result.output
    assert (tmp_path / "architecture.py").read_text(encoding="utf-8") == original


def test_cli_needs_a_package_when_none_is_detected(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path)])

    assert result.exit_code == 1
    assert "could not detect a Python package" in result.output
    assert "--package NAME" in result.output


def test_cli_package_option_overrides_detection(tmp_path: Path) -> None:
    _write_project(tmp_path, {"big/a.py": "", "big/b.py": "", "small/services/x.py": ""})

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path), "--package", "small", "--dry-run"])

    assert result.exit_code == 0
    assert '"small.services",' in result.output


def test_cli_rejects_a_package_with_no_modules(tmp_path: Path) -> None:
    _write_project(tmp_path, {"app/a.py": ""})

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path), "--package", "nope"])

    assert result.exit_code == 1
    assert "no modules of package 'nope'" in result.output


def test_cli_rejects_an_invalid_package_name(tmp_path: Path) -> None:
    _write_project(tmp_path, {"app/a.py": ""})

    result = CliRunner().invoke(cli, ["add", "layered", str(tmp_path), "--package", "my-app"])

    assert result.exit_code == 1
    assert "not a valid package name" in result.output


def test_template_names_complete_in_the_shell() -> None:
    from archetype.check import _complete_template_names

    names = [item.value for item in _complete_template_names(None, None, "c")]  # type: ignore[arg-type]
    assert names == ["celery-best-practices", "clean-architecture"]


# --- package detection never guesses (NetBox: apps at the top level) -------------


def _django_app(root: Path, name: str, *, extra: dict[str, str] | None = None) -> dict[str, str]:
    files = {
        f"{name}/__init__.py": "",
        f"{name}/apps.py": "",
        f"{name}/models.py": "",
        f"{name}/views.py": f"from {name}.models import *\n",
        f"{name}/migrations/__init__.py": "",
        f"{name}/api/__init__.py": "",
        f"{name}/api/views.py": "",
    }
    files.update(extra or {})
    return files


def _netbox_like(root: Path) -> Path:
    """Django apps directly in the project folder, next to the settings package."""
    files: dict[str, str] = {
        "manage.py": "",
        "netbox/__init__.py": "",
        "netbox/settings.py": "",
        "netbox/urls.py": "from dcim import views\nfrom ipam import views\n",
    }
    for app, size in (("dcim", 6), ("ipam", 2), ("circuits", 1)):
        files.update(_django_app(root, app))
        for index in range(size):
            files[f"{app}/extra{index}.py"] = ""
    _write_project(root, files)
    return root


def test_django_template_refuses_to_pick_one_of_several_top_level_apps(tmp_path: Path) -> None:
    project = _netbox_like(tmp_path)

    result = CliRunner().invoke(cli, ["add", "django-best-practices", str(project)])

    assert result.exit_code == 1
    assert "found 3 top-level packages (dcim, ipam, circuits)" in result.output
    assert "look like Django apps" in result.output
    assert "independent([...])" in result.output
    assert not (project / "architecture.py").exists()


def test_other_templates_ask_for_the_package_when_several_exist(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {"alpha/__init__.py": "", "alpha/a.py": "", "beta/__init__.py": "", "beta/b.py": ""},
    )

    result = CliRunner().invoke(cli, ["add", "layered-architecture", str(tmp_path)])

    assert result.exit_code == 1
    assert "won't guess" in result.output
    assert f"archetype add layered-architecture {tmp_path} --package NAME" in result.output


@pytest.mark.parametrize("config_name", ["config", "mysite"])
def test_settings_package_next_to_the_apps_package_is_not_ambiguous(
    tmp_path: Path, config_name: str
) -> None:
    """cookiecutter-django (config/ + project/) and startproject (mysite/ + apps)."""
    _write_project(
        tmp_path,
        {
            f"{config_name}/__init__.py": "",
            f"{config_name}/settings.py": "",
            f"{config_name}/urls.py": "",
            f"{config_name}/wsgi.py": "",
            "shop/__init__.py": "",
            **{key.replace("orders", "shop/orders", 1): value
               for key, value in _django_app(tmp_path, "orders").items()},
        },
    )

    assert templates.detect_package(tmp_path) == "shop"


def test_configured_package_resolves_the_ambiguity(tmp_path: Path) -> None:
    _write_project(
        tmp_path,
        {
            "alpha/__init__.py": "",
            "beta/__init__.py": "",
            "archetype.toml": 'packages = ["beta"]\n',
        },
    )

    assert templates.detect_package(tmp_path) == "beta"


def test_explicit_package_that_is_one_django_app_warns(tmp_path: Path) -> None:
    project = _netbox_like(tmp_path)

    result = CliRunner().invoke(
        cli, ["add", "django-best-practices", str(project), "--package", "dcim"]
    )

    assert "Warning: dcim looks like a single Django app" in result.output


def test_single_package_is_still_detected(tmp_path: Path) -> None:
    _write_project(tmp_path, {"myapp/__init__.py": "", "myapp/api.py": "", "tests/__init__.py": ""})

    assert templates.detect_package(tmp_path) == "myapp"

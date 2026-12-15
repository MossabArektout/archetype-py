"""The rule files in examples/ pass against their projects, and catch what they promise to."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import archetype

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.mark.parametrize("example", ["django", "shop"])
def test_example_rules_pass(example: str) -> None:
    report = archetype.run(EXAMPLES / example, use_cache=False)

    assert report.results, "the example defines no rules"
    assert report.passed, [result.name for result in report.failures]
    assert not report.warnings, [result.name for result in report.warnings]


# One import that breaks each rule of examples/django/architecture.py.
DJANGO_VIOLATIONS = {
    "layers-point-down": ("boxoffice/events/repositories.py", "from . import services"),
    "urls-only-route-to-views": ("boxoffice/orders/urls.py", "from . import services"),
    "views-go-through-services": ("boxoffice/events/views.py", "from . import repositories"),
    "serializers-only-see-domain-objects": (
        "boxoffice/orders/serializers.py",
        "from boxoffice.orders import models",
    ),
    "services-use-repositories-not-models": (
        "boxoffice/events/services.py",
        "from . import models",
    ),
    "domain-depends-only-on-domain": (
        "boxoffice/orders/domain.py",
        "from boxoffice.orders import services",
    ),
    "common-depends-on-nothing": (
        "boxoffice/common/money.py",
        "from boxoffice.events.domain import Event",
    ),
    "domain-does-not-import-django": (
        "boxoffice/events/domain.py",
        "from django.utils import timezone",
    ),
    "apps-use-each-others-services": (
        "boxoffice/orders/services.py",
        "from boxoffice.events import repositories",
    ),
    "payments-gateway-is-private": (
        "boxoffice/orders/services.py",
        "from boxoffice.payments import gateway",
    ),
    "payments-knows-nothing-about-tickets": (
        "boxoffice/payments/services.py",
        "from boxoffice.events.domain import Event",
    ),
    "nothing-depends-on-orders": (
        "boxoffice/events/services.py",
        "from boxoffice.orders import services",
    ),
    "apps-read-settings-through-django": (
        "boxoffice/events/services.py",
        "from config import settings",
    ),
    "no-import-cycles": (
        "boxoffice/accounts/domain.py",
        "from boxoffice.accounts import services",
    ),
}


def test_every_django_rule_has_a_violation_case() -> None:
    report = archetype.run(EXAMPLES / "django", use_cache=False)

    assert {result.name for result in report.results} == set(DJANGO_VIOLATIONS)


@pytest.mark.parametrize("rule_name", sorted(DJANGO_VIOLATIONS))
def test_django_rule_catches_its_violation(tmp_path: Path, rule_name: str) -> None:
    project = tmp_path / "django"
    shutil.copytree(
        EXAMPLES / "django",
        project,
        ignore=shutil.ignore_patterns("__pycache__", ".archetype_cache", "db.sqlite3"),
    )
    relative_path, statement = DJANGO_VIOLATIONS[rule_name]
    source = project / relative_path
    source.write_text(f"{statement}\n{source.read_text(encoding='utf-8')}", encoding="utf-8")

    report = archetype.run(project, use_cache=False)

    failed = {result.name for result in report.failures}
    assert rule_name in failed
    violation_files = {
        Path(violation.file).resolve()
        for result in report.failures
        if result.name == rule_name
        for violation in result.violations
    }
    assert source.resolve() in violation_files

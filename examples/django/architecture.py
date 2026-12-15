"""Architecture rules for the boxoffice Django project.

Every app in ``boxoffice/`` uses the same modules, each with one job:

    urls.py           routes requests to views
    views.py          HTTP in, HTTP out; calls services
    serializers.py    turns domain objects into JSON and JSON into requests
    services.py       use cases; the only API other apps may call
    repositories.py   the only code that queries the database
    models.py         Django ORM models
    domain.py         business rules in plain Python, no Django

Run ``archetype check .`` from this folder. README.md explains each rule.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

from archetype import Violation, current_project, group, imports, module, rule
from archetype.rules import layers, no_cycles

# Modules of one app that other apps may import. Everything else in an app
# (views, repositories, models, the payment gateway...) is private to it.
APP_PUBLIC_MODULES = {"services", "domain"}

# boxoffice.common is a shared kernel, not an app: every app may use it.
SHARED_PACKAGES = {"common"}


with group("Layers"):

    @rule("layers-point-down")
    def layers_point_down() -> None:
        # Listed top to bottom, across all apps. A module may import from its
        # own layer or a lower one, never a higher one: a repository never
        # calls a service, and the domain never sees the ORM.
        layers(
            [
                "boxoffice.*.views",
                "boxoffice.*.serializers",
                "boxoffice.*.services",
                "boxoffice.*.repositories",
                "boxoffice.*.models",
                "boxoffice.*.domain",
            ]
        ).are_ordered()

    @rule("urls-only-route-to-views")
    def urls_only_route_to_views() -> None:
        imports("boxoffice.*.urls").must_only_import_from("boxoffice.*.views")

    @rule("views-go-through-services")
    def views_go_through_services() -> None:
        # Layer order still lets a view skip down to a repository or model.
        # This closes that gap: views see serializers, services, domain
        # objects and errors, and nothing that touches the database.
        imports("boxoffice.*.views").must_only_import_from(
            "boxoffice.*.serializers",
            "boxoffice.*.services",
            "boxoffice.*.domain",
            "boxoffice.common",
        )

    @rule("serializers-only-see-domain-objects")
    def serializers_only_see_domain_objects() -> None:
        # A serializer that reads ORM rows leaks database columns into the
        # API, and lazy relations turn into N+1 queries.
        imports("boxoffice.*.serializers").must_only_import_from(
            "boxoffice.*.domain", "boxoffice.common"
        )

    @rule("services-use-repositories-not-models")
    def services_use_repositories_not_models() -> None:
        imports("boxoffice.*.services").must_not_import("boxoffice.*.models")


with group("Domain"):

    @rule("domain-depends-only-on-domain")
    def domain_depends_only_on_domain() -> None:
        imports("boxoffice.*.domain").must_only_import_from(
            "boxoffice.*.domain", "boxoffice.common"
        )

    @rule("common-depends-on-nothing")
    def common_depends_on_nothing() -> None:
        imports("boxoffice.common").must_only_import_from("boxoffice.common")

    @rule("domain-does-not-import-django")
    def domain_does_not_import_django() -> list[Violation]:
        # The import graph holds this project's modules only, so a third-party
        # package is checked by reading import statements. See
        # https://mossabarektout.github.io/archetype-py/custom-checks/
        project = current_project()
        violations = []
        for pattern in ("boxoffice.*.domain", "boxoffice.common"):
            for name in project.modules(pattern):
                path = project.module_file(name)
                if path is None:
                    continue
                for line, package in _imported_packages(path):
                    if package == "django":
                        violations.append(
                            Violation(
                                module=name,
                                file=path,
                                line=line,
                                message="imports django; keep business rules in plain Python.",
                            )
                        )
        return violations


with group("Apps"):

    @rule("apps-use-each-others-services")
    def apps_use_each_others_services() -> list[Violation]:
        # Apps talk to each other through services (and the domain objects
        # and errors those return), never through models, repositories or
        # views. An app can then change its tables without breaking another.
        project = current_project()
        violations = []
        for source in project.modules("boxoffice"):
            for target in project.imports_of(source):
                source_app, target_app = _app_of(source), _app_of(target)
                if source_app is None or target_app is None or source_app == target_app:
                    continue
                if _module_within_app(target) in APP_PUBLIC_MODULES:
                    continue
                file, line = project.import_location(source, target)
                violations.append(
                    Violation(
                        module=source,
                        file=file,
                        line=line,
                        message=f"reaches into the {target_app} app; use its services.",
                        target=target,
                    )
                )
        return violations

    @rule("payments-gateway-is-private")
    def payments_gateway_is_private() -> None:
        # The provider client is used by payments.services alone, so changing
        # payment provider touches one module.
        module("boxoffice.payments.gateway").only_imported_within("boxoffice.payments.services")

    @rule("payments-knows-nothing-about-tickets")
    def payments_knows_nothing_about_tickets() -> None:
        # Payments charges an amount for a reference. It never imports orders
        # or events, so it could move to its own package unchanged.
        imports("boxoffice.payments").must_only_import_from(
            "boxoffice.payments", "boxoffice.common"
        )

    @rule("nothing-depends-on-orders")
    def nothing_depends_on_orders() -> None:
        # Orders composes accounts, events and payments. If one of them
        # imported orders back, the apps could no longer be read, tested or
        # changed one at a time. The root URLconf includes orders by string,
        # so no module needs to import it.
        module("boxoffice.orders").only_imported_within("boxoffice.orders")


with group("Project"):

    @rule("apps-read-settings-through-django")
    def apps_read_settings_through_django() -> None:
        # Apps read django.conf.settings, never config.settings directly:
        # that would bypass DJANGO_SETTINGS_MODULE and break test settings.
        imports("boxoffice").must_not_import("config")

    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("boxoffice")


def _app_of(name: str) -> str | None:
    """The app a boxoffice module belongs to: boxoffice.events.views -> events."""
    parts = name.split(".")
    if len(parts) < 2 or parts[0] != "boxoffice" or parts[1] in SHARED_PACKAGES:
        return None
    return parts[1]


def _module_within_app(name: str) -> str:
    """boxoffice.events.views -> views; boxoffice.events -> the app package itself."""
    parts = name.split(".")
    return parts[2] if len(parts) > 2 else ""


def _imported_packages(path: Path) -> Iterator[tuple[int, str]]:
    """Yield (line, top-level package) for every absolute import in a file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.lineno, node.module.split(".")[0]

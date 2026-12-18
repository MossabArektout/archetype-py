---
seo_title: 'Hexagonal, Clean and Layered Architecture Rules for Python'
description: >-
  Ready-made architecture tests for layered, hexagonal, clean and modular monolith Python projects, plus Django, FastAPI and Flask apps.
---

# Architecture patterns

Ready-to-use rule sets for common architecture styles. Pick the one closest to your project, copy it into `architecture.py`, and rename `myapp` to your package.

!!! tip "Install a fuller rule set with one command"

    `archetype add` installs curated, tested versions of these patterns and adapts them to your package: `archetype add layered`, `hexagonal`, `clean`, `django`, `fastapi`, `flask` or `celery`. See [Rule templates](templates.md).

Every rule set passes on a project that follows the pattern, and fails on the imports that break it. If your code doesn't follow the pattern yet, start with `@warn` or a [baseline](adopting.md#2-freeze-what-exists-with-a-baseline) instead of fixing everything first.

## Layered architecture

The classic: each layer depends only on the layers below it.

```text
myapp/
├── api/            HTTP routes and schemas
├── services/       business logic
├── repositories/   data access
└── db/             engine, session and models
```

```python title="architecture.py"
from archetype import group, rule
from archetype.rules import layers, no_cycles

with group("Layers"):
    @rule("layers-are-strict")
    def layers_are_strict() -> None:
        layers(
            [
                "myapp.api",
                "myapp.services",
                "myapp.repositories",
                "myapp.db",
            ]
        ).are_adjacent()

with group("Cycles"):
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("myapp")
```

`are_adjacent()` forbids upward imports *and* skipping a layer, so `api` must go through `services` to reach the database. For a looser version that allows downward skips, use `are_ordered()`.

A complete rule file for a layered FastAPI project is in [`examples/fastapi/`](https://github.com/MossabArektout/archetype-py/tree/main/examples/fastapi).

## Hexagonal architecture (ports and adapters)

The domain is at the center and knows nothing about frameworks. The application layer defines use cases and the interfaces (ports) they need. Adapters plug the outside world into those ports: HTTP, databases, message queues.

```text
myapp/
├── domain/          entities and business rules
├── application/     use cases and ports (interfaces)
└── adapters/
    ├── http/        inbound: web routes
    ├── cli/         inbound: commands
    ├── db/          outbound: repository implementations
    └── email/       outbound: notification sender
```

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import independent, layers, no_cycles

with group("Hexagon"):
    @rule("dependencies-point-inward")
    def dependencies_point_inward() -> None:
        layers(
            [
                "myapp.adapters",
                "myapp.application",
                "myapp.domain",
            ]
        ).are_ordered()

    @rule("domain-depends-on-nothing")
    def domain_depends_on_nothing() -> None:
        imports("myapp.domain").must_only_import_from("myapp.domain")

    @rule("application-depends-only-on-domain")
    def application_depends_only_on_domain() -> None:
        imports("myapp.application").must_only_import_from(
            "myapp.application",
            "myapp.domain",
        )

    @rule("adapters-are-independent")
    def adapters_are_independent() -> None:
        independent(
            [
                "myapp.adapters.http",
                "myapp.adapters.cli",
                "myapp.adapters.db",
                "myapp.adapters.email",
            ]
        )

with group("Cycles"):
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("myapp")
```

Adapters talk to each other only through the application layer, which keeps each one replaceable.

!!! note "Third-party imports in the domain"

    `must_only_import_from("myapp.domain")` checks imports of your own modules only. To keep frameworks such as `sqlalchemy` or `django` out of the domain too, list what it may use with `allow_external`:

    ```python
    imports("myapp.domain").must_only_import_from(
        "myapp.domain", allow_external=["stdlib", "pydantic"]
    )
    ```

    See [third-party and standard library packages](rules.md#third-party-and-standard-library-packages).

## Clean architecture

Clean architecture uses the same inward rule as hexagonal architecture, with four rings:

```text
myapp/
├── entities/             enterprise business rules
├── use_cases/            application business rules
├── interface_adapters/   controllers, presenters, gateways
└── frameworks/           web framework, database, external services
```

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import layers, no_cycles

with group("Dependency rule"):
    @rule("dependencies-point-inward")
    def dependencies_point_inward() -> None:
        layers(
            [
                "myapp.frameworks",
                "myapp.interface_adapters",
                "myapp.use_cases",
                "myapp.entities",
            ]
        ).are_ordered()

    @rule("entities-depend-on-nothing")
    def entities_depend_on_nothing() -> None:
        imports("myapp.entities").must_only_import_from("myapp.entities")

with group("Cycles"):
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("myapp")
```

## Modular monolith

One deployable application split into feature modules that could become separate services later. Features never import each other; they share code only through a small shared package, and each exposes a public interface.

```text
myapp/
├── billing/
├── orders/
├── shipping/
└── shared/      code every feature may use
```

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import independent, no_cycles, public_api

with group("Modules"):
    @rule("features-are-independent")
    def features_are_independent() -> None:
        independent(
            [
                "myapp.billing",
                "myapp.orders",
                "myapp.shipping",
            ]
        )

    @rule("shared-does-not-know-features")
    def shared_does_not_know_features() -> None:
        imports("myapp.shared").must_only_import_from("myapp.shared")

    @rule("features-expose-a-public-api")
    def features_expose_a_public_api() -> None:
        for package in ("myapp.billing", "myapp.orders", "myapp.shipping"):
            public_api(package).enforce()

with group("Cycles"):
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("myapp")
```

`public_api(...)` reads each feature's `__all__` and flags imports that reach past it into internal modules. Each feature needs an `__init__.py` that declares `__all__`. See [Public API enforcement](rules.md#public-api-enforcement).

When features must talk to each other, a common approach is to go through the shared package, for example with events or interfaces defined in `myapp.shared`.

## Django projects

Django apps are already packages, so rules can describe how they depend on each other. Two rules most Django projects benefit from:

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import no_cycles

with group("Django"):
    @rule("models-do-not-import-the-web-layer")
    def models_do_not_import_the_web_layer() -> None:
        # Models are imported by everything; keep them free of views and forms.
        for web_module in ("myproject.**.views", "myproject.**.forms", "myproject.**.admin"):
            imports("myproject.**.models").must_not_import(web_module)

    @rule("no-cycles-between-apps")
    def no_cycles_between_apps() -> None:
        no_cycles("myproject")
```

If your project has a `core` or `common` app that other apps build on, protect its direction too:

```python
@rule("core-does-not-import-apps")
def core_does_not_import_apps() -> None:
    imports("myproject.core").must_only_import_from("myproject.core")
```

For a complete, runnable Django project, see [`examples/django/`](https://github.com/MossabArektout/archetype-py/tree/main/examples/django). Its 14 rules keep views away from the database, keep business rules free of Django, and let apps use each other only through their services. The README explains why each rule exists.

## FastAPI projects

A common FastAPI layout splits an `app` package into routers, services, repositories and models, with Pydantic schemas beside them:

```text
app/
├── main.py            # creates FastAPI() and includes the routers
├── dependencies.py    # get_db() and other Depends() providers
├── routers/
├── services/
├── repositories/
├── models/            # SQLAlchemy models
├── schemas/           # Pydantic models
├── db/
└── core/              # settings
```

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import layers, no_cycles

with group("FastAPI"):
    @rule("layers-point-down")
    def layers_point_down() -> None:
        # Routers call services, services call repositories, repositories use models.
        layers([
            "app.routers",
            "app.services",
            "app.repositories",
            "app.models",
        ]).are_ordered()

    @rule("routers-do-not-query-the-database")
    def routers_do_not_query_the_database() -> None:
        # Routers get a session through app.dependencies and hand it to a service.
        imports("app.routers").must_not_import("app.repositories")
        imports("app.routers").must_not_import("app.models")

    @rule("schemas-stay-plain")
    def schemas_stay_plain() -> None:
        # Pydantic schemas are imported everywhere; keep them free of app logic.
        imports("app.schemas").must_only_import_from("app.schemas", "app.core")

    @rule("no-cycles")
    def no_import_cycles() -> None:
        no_cycles("app")
```

`app.dependencies` isn't a layer, so routers can still use `Depends(get_db)`. When a router reaches for a model directly:

```text
FastAPI
=======
  ✓ layers-point-down
  ✗ routers-do-not-query-the-database
    - app/routers/orders.py:3
        imports app.models.order
  ✓ schemas-stay-plain
  ✓ no-cycles
  3 passed, 1 failed
```

`are_ordered()` allows that import, because it points down. The second rule is what keeps routers going through services. If your schemas convert from ORM objects and import `app.models`, add `"app.models"` to the allowed list in `schemas-stay-plain`.

## Flask projects

Flask projects built with an app factory and blueprints usually look like this:

```text
myapp/
├── __init__.py        # create_app() registers the blueprints
├── extensions.py      # db = SQLAlchemy(), and other extensions
├── models.py
├── auth/              # a blueprint
│   ├── __init__.py    # bp = Blueprint(...), then "from myapp.auth import views"
│   └── views.py
└── blog/              # another blueprint
    ├── __init__.py
    └── views.py
```

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import independent, no_cycles

with group("Flask"):
    @rule("models-do-not-import-views")
    def models_do_not_import_views() -> None:
        imports("myapp.models").must_only_import_from("myapp.models", "myapp.extensions")

    @rule("blueprints-are-independent")
    def blueprints_are_independent() -> None:
        # Blueprints share models and extensions, not each other's code.
        independent(["myapp.auth", "myapp.blog"])

    @rule("no-cycles")
    def no_import_cycles() -> None:
        # Allows each blueprint's __init__.py and views.py to import each other.
        no_cycles("myapp", allow_init_cycles=True)
```

The standard blueprint layout is a small import cycle by design: `myapp/blog/__init__.py` imports `views` at the bottom, and `views.py` imports `bp` back from the package. `allow_init_cycles=True` allows exactly that: a package and one of its own submodules importing each other. See [package init cycles](rules.md#package-init-cycles).

Longer cycles are still reported. The classic Flask circular import, a blueprint importing the app factory that registers it, goes through three modules:

```text
Flask
=====
  ✓ models-do-not-import-views
  ✓ blueprints-are-independent
  ✗ no-cycles
    - myapp/__init__.py:8
        imports myapp.blog
  2 passed, 1 failed
```

Blueprints should reach the app through `flask.current_app` instead.

If one blueprint needs a helper from another, such as a `login_required` decorator from `auth`, `blueprints-are-independent` reports it. Move shared helpers into a module both can import, such as `myapp/decorators.py`.

## Combining patterns

Patterns combine. A modular monolith often uses a layered or hexagonal structure inside each feature: write the feature-level rules once, and add a `layers()` rule per feature, or match several features with a pattern such as `myapp.*.api`.

Not sure which pattern your code follows today? Run `archetype init . --infer --dry-run`, which detects layers and independent packages from your import graph. See [Inferring rules](rules.md#inferring-rules-from-your-code).

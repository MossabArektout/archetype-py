---
seo_title: 'Rule Templates for Django, FastAPI, Flask, Celery and Clean Architecture'
description: >-
  Install curated architecture rules with one command: archetype add django-best-practices, fastapi, flask, celery, layered, hexagonal and clean architecture.
---

# Rule templates

`archetype add` installs a curated rule set into your `architecture.py`. Each template encodes the conventions of one framework or architecture style, and adapts to your project when you install it.

```bash
archetype add --list                          # see the templates
archetype add django-best-practices --info    # see what one enforces
archetype add django-best-practices           # install it
archetype check                               # run it
```

| Template | Alias | Enforces |
|---|---|---|
| [`django-best-practices`](#django-best-practices) | `django` | urls → views → serializers/forms → services → selectors → models; HTTP-free services; app internals stay private |
| [`fastapi-best-practices`](#fastapi-best-practices) | `fastapi` | routers go through services; services free of FastAPI; plain schemas and domain |
| [`flask-best-practices`](#flask-best-practices) | `flask` | route handlers go through services; services work outside a request; blueprints stay apart |
| [`celery-best-practices`](#celery-best-practices) | `celery` | tasks delegate to services; lower layers never enqueue; only tasks import celery |
| [`layered-architecture`](#layered-architecture) | `layered` | api → services → repositories → db → domain |
| [`hexagonal-architecture`](#hexagonal-architecture) | `hexagonal`, `ports-and-adapters` | framework-free domain, use cases on ports, independent adapters |
| [`clean-architecture`](#clean-architecture) | `clean` | frameworks → interface adapters → use cases → entities |

Templates combine. A Django project with Celery workers can install both:

```bash
archetype add django
archetype add celery
```

## What installing does

```text
$ archetype add django-best-practices
Added django-best-practices to ./architecture.py, after your existing rules: 6 rules for package boxoffice.
Commented out 4 patterns that match nothing in this project yet; uncomment them when those modules exist:
  boxoffice.*.apis.**
  boxoffice.*.forms.**
  boxoffice.*.selectors.**
  rest_framework

Checked against your code: 6 passing, 0 failing.
Run archetype check . to enforce them.
```

1. **It finds your package, or asks.** Templates are written for a package called `myapp`. `archetype add` renames it to your project's package: the one top-level package (under `src/` for a src layout), or the one listed in `packages` in [`archetype.toml`](configuration.md#packages). A Django settings package (settings plus `urls.py`, `wsgi.py` or `asgi.py`, like cookiecutter-django's `config/`) doesn't count. When several packages remain, `archetype add` doesn't guess: it lists them and asks for `--package NAME`, such as `--package mycompany.billing`.

    Django projects whose apps sit directly in the project folder (`dcim/`, `ipam/`, `circuits/` next to `manage.py`, as in NetBox) have no package that holds the apps, and `django-best-practices` expects one (`mysite/billing`, `mysite/orders`). Passing one of the apps as `--package` would treat that app's subpackages (`dcim.api`, `dcim.tests`) as apps, so `archetype add` says so instead, and a warning repeats it if you pass one anyway. To keep top-level apps apart, list them in an [`independent([...])`](rules.md#independent-packages) rule.
2. **It leaves out what you don't have.** A template lists every module its pattern may use: `selectors`, `forms`, `apis`... A pattern that matches no module in your project is commented out, so the first run has no "matched 0 modules" warnings. The comment stays in the file: uncomment the line when you add those modules. Use `--keep-missing` to keep every pattern instead (useful when you are starting a new project and will create the modules next).

    When that leaves a rule with nothing to check, such as a rule about views in a project without views, the whole rule is commented out and listed in the output, so it never shows as passing. Uncomment it together with its patterns, if it has any, or run `archetype add` again with `--force` once the modules exist.
3. **It never touches your rules.** The template goes at the end of `architecture.py`, between two marker comments. If there is no `architecture.py`, it is created.

    ```python
    # >>> archetype add django-best-practices >>>
    # Added by `archetype add django-best-practices`. Edit these rules freely;
    # `archetype add django-best-practices --force` replaces this block.
    ...
    # <<< archetype add django-best-practices <<<
    ```

4. **It runs the new rules once** and prints which pass and which fail on today's code, so you know right away what to fix, adjust or mark [`@warn`](rules.md).

### Safety

- **Installing twice changes nothing.** The second run says the template is already installed and exits `0`.
- **`--force` replaces only the template's own block** with a fresh copy, for example after upgrading archetype or renaming your package. Edits you made inside that block are lost; everything outside it is kept.
- **Name clashes are refused.** Template rules and functions are prefixed with the template's name (`django-layers-point-down`, `django_layers_point_down`). If `architecture.py` already defines one of them, `archetype add` stops without writing and lists the clashes.
- **A broken `architecture.py` is refused.** If the file has a syntax error, nothing is written.
- **`--dry-run`** prints the exact block that would be added, and writes nothing.

The installed rules are ordinary archetype rules. Edit them like any other: change a pattern, delete a rule you disagree with, or switch one to a warning while you migrate:

```python
from archetype import Violation, current_project, group, imports, rule, warn

with group("Django"):

    @rule("django-views-do-not-build-queries")
    @warn
    def django_views_do_not_build_queries() -> None:
        ...
```

## Django best practices

For projects whose Django apps live in one package (`myapp/orders/`, `myapp/accounts/`), and that split each app by job, as in the [HackSoft Django styleguide](https://github.com/HackSoftware/Django-Styleguide):

```text
myapp/
├── orders/
│   ├── urls.py          routes requests to views
│   ├── views.py         HTTP in, HTTP out (or apis.py for DRF)
│   ├── serializers.py   or forms.py
│   ├── services.py      business logic and writes
│   ├── selectors.py     read queries
│   ├── models.py
│   ├── admin.py
│   └── migrations/
└── accounts/
    └── ...
```

Each of these can be a module (`views.py`) or a package (`views/`).

| Rule | Enforces |
|---|---|
| `django-layers-point-down` | Within and across apps, modules only import downward: urls, views, apis, serializers, forms, services, selectors, models. A model never imports a service; a selector never calls a service. |
| `django-urls-only-route` | URLconfs import views, never services, selectors or models. |
| `django-views-do-not-build-queries` | Views don't import `django.db`: transactions, `Q`, `F` and aggregates belong in services and selectors. Views may still import models, for generic views and `ModelForm`. |
| `django-business-logic-is-http-free` | Services, selectors and models don't import `django.http` or `rest_framework`, so tasks, management commands and tests can call them without a request. |
| `django-apps-do-not-reach-into-other-apps` | An app may import another app's models, services and selectors (foreign keys need models), never its views, apis, urls, admin, migrations, management commands or tests. |
| `django-no-import-cycles` | No import cycles inside the package. |

Assumptions: the project's settings package (`config/`, `mysite/`) is outside the apps package and isn't checked. If your apps are top-level packages next to `manage.py` instead of inside one package, replace `myapp.*` with `*` in the installed patterns. Exclude tests and migrations in `archetype.toml` as [`examples/django/`](https://github.com/MossabArektout/archetype-py/tree/main/examples/django) does.

## FastAPI best practices

```text
myapp/
├── main.py           creates FastAPI() and includes the routers
├── dependencies.py   Depends() providers such as get_db()
├── routers/          path operations (or api/)
├── schemas/          Pydantic request and response models
├── services/         business logic
├── repositories/     data access
├── models/           ORM models
├── domain/           optional: business objects in plain Python
├── db/               engine and session
└── core/             settings
```

| Rule | Enforces |
|---|---|
| `fastapi-layers-point-down` | routers/api → services → repositories → models, never upward. |
| `fastapi-routers-do-not-touch-persistence` | Routers don't import repositories or ORM models: they call services. They can still get a session from `dependencies`. |
| `fastapi-services-are-http-free` | Services and repositories don't import `fastapi` or `starlette`. Raise your own exceptions and map them to `HTTPException` in the router or an exception handler. |
| `fastapi-schemas-stay-plain` | Schemas import only schemas, the domain and core settings, never routers, services, repositories or ORM models. |
| `fastapi-domain-is-framework-free` | The domain imports only itself: no FastAPI, Starlette, SQLAlchemy or SQLModel. |
| `fastapi-no-import-cycles` | No import cycles inside the package. |

Assumptions: SQLModel projects that use one class as both table and schema will see `fastapi-routers-do-not-touch-persistence` report routers importing `models`; move the response models to `schemas`, or delete that rule.

## Flask best practices

```text
myapp/
├── __init__.py       create_app() registers the blueprints
├── extensions.py     db = SQLAlchemy() and other extensions
├── auth/             a blueprint: __init__.py and routes.py (or views.py)
├── blog/             another blueprint
├── services/         business logic (services.py, or per blueprint)
├── repositories/     data access
├── models/           ORM models
└── domain/           optional: business objects in plain Python
```

Patterns use `**`, so `myapp/services.py`, `myapp/blog/services.py` and `myapp/services/posts.py` are all services.

| Rule | Enforces |
|---|---|
| `flask-layers-point-down` | routes/views → services → repositories → models, never upward. |
| `flask-routes-go-through-services` | Route handlers don't import repositories, models or `sqlalchemy`: they parse the request and call a service. |
| `flask-services-work-outside-requests` | Services, repositories and the domain don't import `flask` (`request`, `g`, `session`, `abort`, `current_app`), so CLI commands and workers can call them. |
| `flask-blueprints-keep-their-routes-private` | One blueprint's handlers never import another's. Move shared helpers, such as a `login_required` decorator, to a common module. |
| `flask-no-import-cycles` | No import cycles, except a blueprint's `__init__.py` and its own routes importing each other ([package init cycles](rules.md#package-init-cycles)). |

## Celery best practices

Install it next to a framework template. Task modules are `tasks.py` or a `tasks/` package at any depth.

| Rule | Enforces |
|---|---|
| `celery-tasks-delegate-to-services` | Tasks don't import repositories, views, apis, routers, routes, urls, serializers or forms. A task unpacks its arguments and calls a service, so the logic runs the same with or without a worker. |
| `celery-lower-layers-do-not-enqueue-tasks` | Models, repositories, selectors and the domain never import tasks. Enqueue from a service (or a view), after the data the task needs is saved. |
| `celery-stays-in-tasks` | Services, selectors, repositories, models, the domain and the web layer don't import `celery`. Only task modules and the Celery app module (`myapp/celery.py`) do. |

## Layered architecture

```text
myapp/
├── api/            presentation: routes, CLI commands, request schemas
├── services/       business logic and use cases
├── repositories/   data access
├── db/             engine, session and ORM models
└── domain/         optional: business objects every layer may use
```

| Rule | Enforces |
|---|---|
| `layered-layers-point-down` | Each layer imports only layers below it. |
| `layered-api-goes-through-services` | The api layer doesn't skip to repositories or db. |
| `layered-domain-depends-on-nothing` | The domain imports only itself. |
| `layered-no-import-cycles` | No import cycles inside the package. |

Settings, utilities and `main.py` are outside every layer and are not checked. For a stricter version where every layer may only use the one directly below it, change `are_ordered()` to `are_adjacent()`.

## Hexagonal architecture

```text
myapp/
├── domain/          entities and business rules, plain Python
├── application/     use cases
│   └── ports.py     interfaces the use cases need (or myapp/ports/)
├── adapters/
│   ├── http/        inbound: drive the use cases
│   ├── cli/
│   ├── db/          outbound: implement the ports
│   └── email/
└── main.py          composition root: wires adapters to use cases
```

| Rule | Enforces |
|---|---|
| `hexagonal-dependencies-point-inward` | adapters → application → domain, never outward. |
| `hexagonal-domain-depends-on-nothing` | The domain imports only itself, the standard library and `typing_extensions`. Add pure libraries such as `attrs` to `allow_external` if your domain uses them. |
| `hexagonal-application-depends-only-on-domain` | Use cases import the domain and ports, never an adapter. |
| `hexagonal-ports-depend-only-on-domain` | Ports mention domain types and nothing else. |
| `hexagonal-adapters-are-independent` | Every package under `adapters/` is independent of the others: they meet only through the application. New adapters are picked up automatically. |
| `hexagonal-no-import-cycles` | No import cycles inside the package. |

The composition root (`main.py`, `bootstrap.py`) may import anything, so no rule covers it.

## Clean architecture

```text
myapp/
├── entities/             enterprise business rules
├── use_cases/            application business rules
├── interface_adapters/   controllers, presenters, gateways
└── frameworks/           web framework, database, external services
```

| Rule | Enforces |
|---|---|
| `clean-dependencies-point-inward` | frameworks → interface adapters → use cases → entities, never outward. |
| `clean-entities-depend-on-nothing` | Entities import only themselves, the standard library and `typing_extensions`. |
| `clean-use-cases-depend-only-on-entities` | Use cases import only use cases and entities. |
| `clean-use-cases-are-framework-free` | Use cases don't import Django, FastAPI, Flask, Starlette, SQLAlchemy, SQLModel, Celery, requests, httpx, boto3 or redis. Frameworks your project doesn't install are commented out on install. |
| `clean-no-import-cycles` | No import cycles inside the package. |

## When your layout differs

If a style fits your project as it is, an [architecture preset](presets.md) gives you its rules in one line of `architecture.py`, kept up to date by archetype instead of copied in.

Templates are a starting point. After installing, edit the block: rename a layer (`myapp.api` to `myapp.web`), add an allowed import, or delete a rule. For a layout none of these fit, [`archetype init --infer`](rules.md#inferring-rules-from-your-code) writes rules from the structure your code already has, and [Architecture patterns](patterns.md) explains each style in more detail.

## Adding a template

Templates live in [`archetype/templates/`](https://github.com/MossabArektout/archetype-py/tree/main/archetype/templates). To add one:

1. Write `archetype/templates/<name>.tmpl`: ordinary `architecture.py` source for a package called `myapp`. Start with a comment that shows the expected layout; `--info` prints it.
2. Prefix every rule name with the template's first word (`django-`) and every function with the same word (`django_`), so templates can be installed side by side. Give every rule a one-line docstring: `--info` shows it.
3. Put a quoted pattern on a line of its own (`"myapp.*.selectors.**",`) when the module is optional: it is commented out when the project doesn't have it. A pattern written inline, such as `imports("myapp.*.urls.**")`, is always kept. Only do this inside lists and tuples, where removing an item that matches nothing changes nothing. A rule whose loops or `layers([...])` end up with nothing to check is commented out whole.
4. Don't define module-level variables or a module docstring: the block is appended to someone else's file.
5. Register it in `TEMPLATES` in `archetype/templates/__init__.py` with a one-line summary and short aliases.
6. In `tests/test_templates.py`, add a small project that follows the template to `PROJECTS`, and one import that breaks each rule to `VIOLATIONS`. The tests check that every rule passes on the project and fails on its violation.
7. Document the template on this page.

# Django example

`boxoffice` is a small event ticketing site, built the way many Django teams
build larger apps: business rules in plain Python, database access behind
repositories, and apps that talk to each other only through their services.
[`architecture.py`](./architecture.py) has 14 rules that keep it that way, and
they all pass.

```text
architecture.py       the rules
archetype.toml        leaves tests/ and migrations out of the rules
manage.py
config/               settings and the root URLconf
boxoffice/
    common/           Money and base errors, shared by every app
    accounts/         customer profiles on top of Django's users
    events/           the event catalogue and seat inventory
    payments/         card payments through a provider client
    orders/           buying tickets; uses accounts, events and payments
tests/
```

Each app uses the same modules, and each module has one job:

| Module | Job | May import |
|---|---|---|
| `urls.py` | Routes requests to views | its views |
| `views.py` | HTTP in, HTTP out | serializers, services, domain |
| `serializers.py` | Domain objects to JSON, JSON to request objects | domain |
| `services.py` | Use cases, transactions; the app's API for other apps | repositories, domain, other apps' services |
| `repositories.py` | The only code that queries the database | models, domain |
| `models.py` | Django ORM models | domain (for choices) |
| `domain.py` | Business rules as frozen dataclasses, no Django | other domain modules, `common` |
| `gateway.py` | The payment provider client (payments only) | `common` |

`admin.py` and `apps.py` are Django plumbing and sit outside the layers. The
Django admin edits ORM models directly; that is what it is for.

## Run it

The architecture check reads the source code. It does not import Django or
your settings, so it only needs archetype:

```bash
pip install archetype-py
cd examples/django
archetype check .
```

```text
Summary: 14 passed, 0 failed, 0 warned, 0 skipped, 14 total rules.
```

To run the site and its tests, install Django 5.2 too:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py test            # all 19 tests
python manage.py runserver       # then open http://127.0.0.1:8000/events/
```

The domain tests need neither Django nor a database, because the domain
rules keep Django out of `domain.py`:

```bash
python -m unittest tests.test_domain
```

## See a rule fail

Make a view read the database directly. In `boxoffice/events/views.py`,
change the import line to:

```python
from . import repositories, serializers, services
```

```text
  ✗ views-go-through-services
    Allowed imports for 'boxoffice.*.views': boxoffice.*.serializers,
boxoffice.*.services, boxoffice.*.domain, boxoffice.common.
    - boxoffice/events/views.py:4
        imports boxoffice.events.repositories
...
Summary: 13 passed, 1 failed, 0 warned, 0 skipped, 14 total rules.
```

`archetype check` exits with `1`, so CI fails. Every rule has a test like
this in [`tests/test_examples.py`](../../tests/test_examples.py) of the
archetype repository.

## The rules

### Layers

| Rule | Why |
|---|---|
| `layers-point-down` | One `layers([...]).are_ordered()` call covers every app: views, serializers, services, repositories, models, domain, top to bottom. A repository never calls a service, and the domain never imports the ORM. `boxoffice.*.views` matches the views of every app. |
| `urls-only-route-to-views` | URLconfs route; they hold no logic. |
| `views-go-through-services` | Layer order alone still lets a view skip down to a repository or a model. An allowlist (`must_only_import_from`) closes the gap: a view can't run a query, so every query lives in a repository where it can be found, reused and optimized. |
| `serializers-only-see-domain-objects` | A serializer that reads ORM rows turns lazy relations into N+1 queries and puts column names into the API. Serializers here take domain objects. |
| `services-use-repositories-not-models` | Services decide *what* happens; repositories decide *how* it is stored. Keeping ORM queries out of services keeps them short and lets tests check rules without building querysets. |

### Domain

| Rule | Why |
|---|---|
| `domain-depends-only-on-domain` | Business rules (seats left, ticket limits, order states) depend on nothing but other business rules. |
| `common-depends-on-nothing` | `common` is imported by every app, so it must not import any of them back. |
| `domain-does-not-import-django` | A [custom check](https://mossabarektout.github.io/archetype-py/custom-checks/). archetype's import graph holds your own modules only, so a rule like `must_not_import("django")` has nothing to match. This check reads the import statements of `domain.py` and `common/` instead. It is why `tests/test_domain.py` runs without Django. |

### Apps

| Rule | Why |
|---|---|
| `apps-use-each-others-services` | A custom check: an app may import another app's `services` and `domain` (for the objects and errors services return), nothing else. Events can then change its tables, queries or views without breaking orders. |
| `payments-gateway-is-private` | `module(...).only_imported_within(...)` keeps the provider client private to `payments.services`. Switching provider touches one file. |
| `payments-knows-nothing-about-tickets` | Payments charges an amount for a reference and never imports orders or events. It could move to its own package unchanged. |
| `nothing-depends-on-orders` | Orders combines the other apps. If one of them imported orders back, no app could be understood, tested or changed alone. |

### Project

| Rule | Why |
|---|---|
| `apps-read-settings-through-django` | Apps read `django.conf.settings`. Importing `config.settings` directly bypasses `DJANGO_SETTINGS_MODULE`, so test and production settings stop applying. |
| `no-import-cycles` | A cycle fails at import time ("partially initialized module") as soon as the import order changes, and it ties apps together so neither can change alone. |

## Design decisions

- **Domain objects are frozen dataclasses, not models.** Methods such as
  `Event.reserve()` and `Order.mark_paid()` return a new object or raise a
  `DomainError`. They are tested in microseconds, without a database.
- **Repositories translate.** They query the ORM and return domain objects,
  so nothing above them ever holds a model instance or a queryset.
- **Services are each app's API.** Exporting names from an app's
  `__init__.py` would import models while Django is still loading apps,
  which raises `AppRegistryNotReady`. Importing `boxoffice.events.services`
  avoids that.
- **Foreign keys use strings.** `models.ForeignKey("events.Event", ...)`
  links tables without importing another app's models, so
  `apps-use-each-others-services` holds for models too.
- **Views map errors to status codes.** `NotFound` becomes 404,
  `PaymentDeclined` 402, and any other `DomainError` 409. Views stay the
  only code that knows about HTTP.
- **The card is charged outside the database transaction.** A slow
  provider never holds row locks. If the charge is declined, the seats go
  back on sale and the order is cancelled.
- **Tests and migrations are excluded** in [`archetype.toml`](./archetype.toml).
  The rules describe application code. Tests may import models to set up
  data, and Django generates migrations.

## Use it in your project

1. Copy `architecture.py` and `archetype.toml` to your project root, next to
   `manage.py`.
2. Replace `boxoffice` with your package name. If your apps sit at the top
   level instead of inside one package, use patterns such as `*.views`
   instead of `boxoffice.*.views`.
3. Replace the app-specific rules (`payments-*`, `nothing-depends-on-orders`)
   with the boundaries your own apps need.
4. Run `archetype check .`. On an existing project, start with
   `archetype check . --write-baseline baseline.json` and fix the
   violations over time. See [Adopting archetype](https://mossabarektout.github.io/archetype-py/adopting/).

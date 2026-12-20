---
seo_title: 'Architecture Presets: Layered, Hexagonal and Django Apps in One Line'
description: >-
  Enforce a layered, hexagonal (ports and adapters) or Django apps architecture with one call in architecture.py: archetype.presets expands to named, configurable rules.
---

# Architecture presets

A preset turns "we do layered", "we do hexagonal" or "our Django apps stay apart" into rules, with one call in `architecture.py`:

```python
from archetype import use
from archetype.presets import django_apps, hexagonal, layered

use(layered(["api", "services", "repositories", "db"], root="myapp"))
```

```text
$ archetype check
  ✓ layered-layers-point-down
  ✓ layered-no-import-cycles
```

Each preset expands to ordinary named rules. They are reported, filtered with `--rule`, grouped and given a policy in `archetype.toml` exactly like the rules you write by hand, and they sit next to them in the same file.

| Preset | Rules |
|---|---|
| [`layered()`](#layered) | layers point down (or only to the next layer); no import cycles |
| [`hexagonal()`](#hexagonal) | dependencies point inward; domain imports only itself and no framework; ports depend only on the domain; independent adapters; no import cycles |
| [`django_apps()`](#django_apps) | apps never import each other, except shared code; shared code imports no app; no import cycles |

## Presets or templates?

Both encode a common architecture. They suit different needs:

- A **preset** is one line. Its rules come from archetype, so they improve when you upgrade, and you configure them with arguments. Use one when the style fits as it is.
- A [**template**](templates.md) (`archetype add hexagonal`) copies the rules' source into `architecture.py`, where you edit them freely. Use one when you want to adapt the rules beyond what the arguments allow.

## layered

```python
use(layered(["api", "services", "repositories", "db"], root="myapp"))
```

Lists the layers from the top (nothing imports it) to the bottom (it imports no other layer). With `root`, each entry is a package inside it: `myapp.api`, `myapp.services` and so on. Without `root`, each entry is a full [module pattern](rules.md), wildcards included:

```python
use(layered(["myapp.*.views", "myapp.*.services", "myapp.*.models"]))
```

| Rule | Checks |
|---|---|
| `layered-layers-point-down` | A layer never imports a layer above it. |
| `layered-no-import-cycles` | With `root` only: no import cycle anywhere under `root`. |

Options:

- `adjacent=True` also forbids skipping a layer: `api` may import `services` but not `repositories`. The first rule is then named `layered-layers-are-adjacent`.
- `indirect=True` also reports a lower layer reaching a higher one through modules outside the layers, such as `db -> utils -> api`.

## hexagonal

```python
use(
    hexagonal(
        domain="domain",
        application="application",
        adapters="adapters",
        ports="application.ports",
        root="myapp",
        forbid_external_in_domain=["django", "sqlalchemy", "requests"],
    )
)
```

| Rule | Checks |
|---|---|
| `hexagonal-dependencies-point-inward` | Adapters may import the application and the domain, the application only the domain. Never the other way. |
| `hexagonal-domain-imports-only-domain` | The domain imports no other module of the project. |
| `hexagonal-domain-is-framework-free` | When `forbid_external_in_domain` is given: the domain imports none of those packages. Every forbidden import is reported, not only the first package's. |
| `hexagonal-ports-depend-only-on-domain` | When `ports` is given: ports import only themselves and the domain. |
| `hexagonal-adapters-are-independent` | Modules directly inside `adapters` (`adapters.http`, `adapters.db`) never import each other. Turn off with `independent_adapters=False`. |
| `hexagonal-no-import-cycles` | With `root` only: no import cycle anywhere under `root`. |

The composition root that wires adapters to use cases (`main.py`, `bootstrap.py`) belongs to no ring, so it may import anything.

## django_apps

```python
use(django_apps("mysite", shared=["mysite.core", "mysite.orders.api"], exclude=["mysite.config"]))
```

Every package directly inside `root` is an app. Plain modules there, such as `urls.py`, `settings.py` or `wsgi.py`, are not apps and are not checked, so the root URLconf can import every app's views.

- `shared` lists what every app may import: a whole app (`mysite.core`), a package outside `root` (`common`), or one part of an app, such as `mysite.orders.api` as the public interface of the orders app.
- `exclude` lists packages inside `root` that are not apps, such as a settings package. They are not checked.

By default apps are fully independent: no app imports another unless the target is shared. That is the goal of this style, but most Django projects get there gradually, because a `ForeignKey` to another app's model is normal Django. To allow that and keep everything else private, share every app's models with a wildcard:

```python
use(django_apps("mysite", shared=["mysite.*.models"]))
```

Billing may then import `mysite.orders.models`, but not `mysite.orders.views`. Because shared code must not import apps, a `models.py` that imports another app's views is still reported. Add more of each app's modules the same way, such as `"mysite.*.selectors"`, or tighten the list as the apps separate.

On an existing project, you can also start the rule as a warning and fix it over time: see [Adjusting a preset's rules](#adjusting-a-presets-rules).

| Rule | Checks |
|---|---|
| `django-apps-are-independent` | A module of one app never imports a module of another app, unless the target is shared. |
| `django-apps-shared-does-not-import-apps` | When `shared` is given: shared code imports no app's modules, so every app can depend on it. Shared code inside an app may still import its own app. |
| `django-apps-no-import-cycles` | No import cycle anywhere under `root`. |

```text
$ archetype check
  ✗ django-apps-are-independent
    - mysite/billing/views.py:3
        imports mysite.orders.models
  ✓ django-apps-shared-does-not-import-apps
  ✓ django-apps-no-import-cycles
```

For finer Django conventions (thin views, services and selectors, private app internals), install the [`django-best-practices` template](templates.md#django-best-practices) as well or instead.

## Common options

Every preset takes:

- `name`, the prefix of its rule names (`"layered"`, `"hexagonal"`, `"django-apps"` by default). Rule names must be unique, so two presets of one kind need different names:

    ```python
    use(layered(["api", "services", "db"], root="shop"))
    use(layered(["handlers", "jobs", "db"], root="worker", name="worker-layers"))
    ```

- `group`, a [group](rules.md) for its rules. By default it is the `with group(...)` block the preset is built in, if any.

Arguments are checked when `architecture.py` loads. A misspelled pattern, a string where a list is expected (`shared="mysite.core"`) or two identical layers stop the check with an error that names the argument. A pattern that is valid but matches nothing in your project is reported as a warning on the rule that uses it, with suggestions.

## Adjusting a preset's rules

Change a preset rule's policy by its name in the [`[rules]` table](configuration.md#rules) of `archetype.toml`, the same as any rule:

```toml
[rules]
"hexagonal-domain-imports-only-domain" = "warning"   # or "off"
```

To change what a rule checks beyond its arguments, turn it `off` and write your own version next to the preset, or install the matching [template](templates.md) and edit its source.

A preset is a plain object: `preset.rule_names` lists the rules it makes, and iterating it yields the rule functions, so you can also pass it to [`archetype.run(rules=...)`](python-api.md).

---
seo_title: 'Tutorial: Enforce a Layered Architecture in Python | archetype'
description: >-
  Build a complete set of architecture rules for a sample Python project, from the first forbidden import to layers, cycles and a CI check.
---

# Tutorial

In this tutorial you'll add architecture rules to a small online shop, step by step: from a first rule, through layers and cycles, to running the rules in pytest and CI. Every output on this page comes from running the commands on the project shown.

It takes about 15 minutes. You need Python 3.11 or newer.

## The project

The shop has four layers. HTTP routes call services, services call repositories, and repositories talk to the database. A `core` package holds shared helpers.

```text
shop/
├── __init__.py
├── api/
│   ├── __init__.py
│   └── routes.py
├── services/
│   ├── __init__.py
│   └── orders.py
├── repositories/
│   ├── __init__.py
│   └── order_repository.py
├── db/
│   ├── __init__.py
│   └── session.py
└── core/
    ├── __init__.py
    └── money.py
```

To follow along, create these files. All the `__init__.py` files are empty. The finished project, with the rules from step 3, is also in [`examples/shop`](https://github.com/MossabArektout/archetype-py/tree/main/examples/shop) on GitHub.

=== "shop/api/routes.py"

    ```python
    from shop.services import orders


    def create_order(payload: dict) -> dict:
        return orders.place_order(payload["items"])
    ```

=== "shop/services/orders.py"

    ```python
    from shop.core import money
    from shop.repositories import order_repository


    def place_order(items: list[dict]) -> dict:
        total = money.total(items)
        return order_repository.save({"items": items, "total": total})
    ```

=== "shop/repositories/order_repository.py"

    ```python
    from shop.db import session


    def save(order: dict) -> dict:
        session.add(order)
        return order
    ```

=== "shop/db/session.py"

    ```python
    _rows: list[dict] = []


    def add(row: dict) -> None:
        _rows.append(row)
    ```

=== "shop/core/money.py"

    ```python
    def total(items: list[dict]) -> int:
        return sum(item["price"] for item in items)
    ```

Then install archetype in the project's environment:

```bash
pip install archetype-py
```

## Step 1: your first rule

The most common architecture rule is that HTTP handlers never talk to the database directly. Create `architecture.py` next to the `shop` folder:

```python title="architecture.py"
from archetype import imports, rule


@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("shop.api").must_not_import("shop.db")
```

`imports("shop.api")` selects every module in the `shop.api` package, and `must_not_import("shop.db")` fails if any of them imports a module in `shop.db`.

Run it:

```console
$ archetype check .
General
=======
  ✓ api-must-not-import-db
  1 passed, 0 failed
Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules.
```

The rule passes, because the routes only use services.

## Step 2: catch a violation

Now imagine a teammate adds a quick shortcut to the routes:

```python title="shop/api/routes.py" hl_lines="1"
from shop.db import session
from shop.services import orders


def create_order(payload: dict) -> dict:
    return orders.place_order(payload["items"])


def list_orders() -> list[dict]:
    return session._rows
```

Run the check again:

```console
$ archetype check .
General
=======
  ✗ api-must-not-import-db
    - shop/api/routes.py:1
        imports shop.db.session
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

The run fails with exit code `1`, and names the file, the line and the module that was imported. In CI, this is what stops the pull request.

Undo the change to `routes.py` before moving on.

## Step 3: describe the whole architecture

One rule per forbidden pair gets long. `layers()` states the whole order at once: each layer may import the layers below it, never the ones above. `no_cycles()` makes sure no group of modules imports each other in a loop.

Groups organize the report. Replace `architecture.py` with:

```python title="architecture.py"
from archetype import group, imports, rule
from archetype.rules import layers, no_cycles

with group("Layers"):
    @rule("layers-are-ordered")
    def layers_are_ordered() -> None:
        layers(
            [
                "shop.api",
                "shop.services",
                "shop.repositories",
                "shop.db",
            ]
        ).are_ordered()

    @rule("api-must-not-import-db")
    def api_must_not_import_db() -> None:
        imports("shop.api").must_not_import("shop.db")

with group("Cycles"):
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("shop")
```

```console
$ archetype check .
Layers
======
  ✓ layers-are-ordered
  ✓ api-must-not-import-db
  2 passed, 0 failed

Cycles
======
  ✓ no-import-cycles
  1 passed, 0 failed
Summary: 3 passed, 0 failed, 0 warned, 0 skipped, 3 total rules.
```

Why keep `api-must-not-import-db` when `layers()` exists? Because `are_ordered()` allows a layer to skip downward: `shop.api` importing `shop.db` is a downward import, so `layers()` alone would allow it. To forbid all skipping, use `are_adjacent()` instead. See [Strict layering](rules.md#strict-layering-no-skipping).

## Step 4: typos don't pass silently

A rule that selects nothing would always pass, which hides mistakes. Change `"shop.api"` to `"shop.apis"` in the last rule and run the check:

```console
$ archetype check .
Layers
======
  ✓ layers-are-ordered
  ⚠ api-must-not-import-db
    Source pattern 'shop.apis' matched 0 modules. Did you mean: shop.api, shop.api.routes, shop.db?
  1 passed, 0 failed

Cycles
======
  ✓ no-import-cycles
  1 passed, 0 failed
Summary: 2 passed, 0 failed, 1 warned, 0 skipped, 3 total rules.
```

The rule is reported as a warning, with suggestions. Fix the typo before moving on.

## Step 5: let archetype write the rules

On a real codebase, you may not know the architecture well enough to write every rule by hand. `archetype init --infer` reads the import graph and proposes rules that describe what the code already does. Try it in a copy of the project, or move your `architecture.py` aside first:

```console
$ archetype init . --infer

Analyzed shop: 11 modules, 4 internal imports, 5 top-level components.

  Layers       api → services → repositories → db
  Independent  none found
  Cycles       none ✓

Wrote ./architecture.py: 2 rules, all passing today.
Run archetype check . to see them.
```

The generated file explains each rule with the evidence it found:

```python title="architecture.py (generated)"
with group("Layers"):
    # Dependencies flow top to bottom; nothing imports upward today:
    #   shop.api -> shop.services (1 import)
    #   shop.services -> shop.repositories (1 import)
    #   shop.repositories -> shop.db (1 import)
    # No layer is skipped either: swap in are_adjacent() for the strict version.
    @rule("layers-flow-downward")
    def layers_flow_downward() -> None:
        layers(
            [
                "shop.api",
                "shop.services",
                "shop.repositories",
                "shop.db",
            ]
        ).are_ordered()


with group("Cycles"):
    # There are no import cycles today. Keep it that way.
    @rule("no-import-cycles")
    def no_import_cycles() -> None:
        no_cycles("shop")
```

Inferred rules always pass on the day they're written. Problems that already exist are added as `@warn` rules, so you see them without failing the build. Use `--dry-run` to print the file instead of writing it.

## Step 6: adopt rules on code that already breaks them

Real projects rarely start clean. Suppose the database layer already reaches back up into the services:

```python title="shop/db/session.py" hl_lines="1"
from shop.services import orders

_rows: list[dict] = []


def add(row: dict) -> None:
    _rows.append(row)
```

That breaks two rules at once: it's an upward import, and it closes a loop (`db → services → repositories → db`):

```console
$ archetype check .
Layers
======
  ✗ layers-are-ordered
    - shop/db/session.py:1
        imports shop.services.orders
  ✓ api-must-not-import-db
  1 passed, 1 failed

Cycles
======
  ✗ no-import-cycles
    - shop/db/session.py:1
        imports shop.services.orders
  0 passed, 1 failed
Summary: 1 passed, 2 failed, 0 warned, 0 skipped, 3 total rules.
```

You can't always fix old problems before turning the rules on. A **baseline** records the violations that exist today, so only new ones fail:

```bash
archetype check . --write-baseline archetype-baseline.json
```

Commit `archetype-baseline.json`, and check against it from now on:

```console
$ archetype check . --baseline archetype-baseline.json
Layers
======
  ✓ layers-are-ordered
  ✓ api-must-not-import-db
  2 passed, 0 failed

Cycles
======
  ✓ no-import-cycles
  1 passed, 0 failed
Summary: 3 passed, 0 failed, 0 warned, 0 skipped, 3 total rules.
```

The old violations are suppressed, but a new one still fails. If someone now adds `from shop.db import session` to the routes:

```console
$ archetype check . --baseline archetype-baseline.json
Layers
======
  ✓ layers-are-ordered
  ✗ api-must-not-import-db
    - shop/api/routes.py:1
        imports shop.db.session
  1 passed, 1 failed

Cycles
======
  ✓ no-import-cycles
  1 passed, 0 failed
Summary: 2 passed, 1 failed, 0 warned, 0 skipped, 3 total rules.
```

[Adopting archetype in an existing codebase](adopting.md) covers more ways to roll rules out gradually.

Undo both changes and delete the baseline file before moving on.

## Step 7: run the rules in pytest

With archetype installed, pytest collects `architecture.py` and runs each rule as a test. You don't need any configuration:

```console
$ pytest -v
...
architecture.py::Layers::layers-are-ordered PASSED                [ 33%]
architecture.py::Layers::api-must-not-import-db PASSED            [ 66%]
architecture.py::Cycles::no-import-cycles PASSED                  [100%]
```

That means the rules run wherever your tests already run.

## Step 8: run the rules in CI

For GitHub Actions, add one step. The action checks out the code, installs Python and archetype, and runs `archetype check`:

```yaml title=".github/workflows/architecture.yml"
name: Architecture

on:
  pull_request:
  push:
    branches: [main]

jobs:
  archetype:
    runs-on: ubuntu-latest
    steps:
      - uses: MossabArektout/archetype-py@v0.7.0
```

Violations show up as annotations on the lines they point at, directly in the pull request. Other CI systems and pre-commit are covered in [CI and integrations](integrations.md).

## Step 9: write your own check

Built-in checks cover the common cases. For anything else, a rule can read the import graph itself. This one limits how many modules each service imports:

```python title="architecture.py"
from archetype import Violation, current_project, rule


@rule("services-import-at-most-three-modules")
def services_have_small_fan_out() -> list[Violation]:
    project = current_project()
    violations = []
    for module in project.modules("shop.services"):
        imported = project.imports_of(module)
        if len(imported) > 3:
            file, line = project.import_location(module, imported[0])
            violations.append(
                Violation(
                    module=module,
                    file=file,
                    line=line,
                    message=f"'{module}' imports {len(imported)} modules (limit 3).",
                )
            )
    return violations
```

A custom check returns a list of violations, and an empty list means it passed. It works everywhere built-in rules do: the CLI, pytest, baselines and reports. See [Writing custom checks](custom-checks.md) for more, including a cookbook of ready-made checks.

## What you learned

- Rules live in `architecture.py`, and `archetype check .` runs them.
- `imports()`, `layers()` and `no_cycles()` cover most architectures. [Writing rules](rules.md) lists every check.
- `archetype init --infer` writes rules from the code you already have.
- Baselines let you turn rules on before old problems are fixed.
- The same rules run in pytest and CI without extra setup.

Next, browse the [rule recipes](recipes.md) and [architecture patterns](patterns.md) for rules you can copy into your own project.

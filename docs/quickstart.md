---
seo_title: 'Quick Start: Your First Python Architecture Test | archetype'
description: >-
  Write your first architecture rule in two minutes: forbid the API layer from importing the database, run archetype check, and read the violation.
---

# Quick start

This page takes about two minutes. You'll write one rule, run it, and see what a violation looks like.

## 1. Install archetype

```bash
pip install archetype-py
```

Other package managers are covered in [Installation](installation.md).

## 2. Write a rule

Rules live in a file called `architecture.py` at the root of your project. A rule is a plain Python function with the `@rule` decorator:

```python title="architecture.py"
from archetype import imports, rule


@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("myapp.api").must_not_import("myapp.db")
```

Replace `myapp.api` and `myapp.db` with two packages from your own project. Patterns are dotted module names, and `myapp.api` covers every module inside that package too.

!!! tip "Don't want to write rules by hand?"

    Run `archetype init . --infer` instead. It reads the structure your code already has and writes an `architecture.py` with rules that pass today. See [Inferring rules](rules.md#inferring-rules-from-your-code).

## 3. Run it

```console
$ archetype check .
General
=======
  ✓ api-must-not-import-db
  1 passed, 0 failed
Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules.
```

The run exits with code `0`, so CI passes.

## 4. See a violation

When a module in `myapp.api` imports anything in `myapp.db`, the same command fails with code `1`, and tells you exactly where:

```text
General
=======
  ✗ api-must-not-import-db
    - myapp/api/routes.py:1
        imports myapp.db.session
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

`myapp/api/routes.py:1` is the import to remove. Many terminals and editors let you click it.

## Next steps

<div class="grid cards" markdown>

-   :material-school-outline: __[Tutorial](tutorial.md)__

    Build a complete rule set on a sample project: layers, cycles, inference, baselines, pytest and CI.

-   :material-book-open-variant: __[Writing rules](rules.md)__

    Every built-in check, module patterns, and decorators like `@warn` and `@since`.

-   :material-content-copy: __[Rule recipes](recipes.md)__

    Copy-paste rules for the checks teams reach for first.

-   :material-github: __[CI and integrations](integrations.md)__

    Run your rules on every pull request.

</div>

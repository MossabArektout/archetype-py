---
seo_title: 'Architecture Tests for a Python Monorepo | archetype'
description: >-
  Check several Python projects in one repository, each with its own architecture.py and its own rules, from the CLI, pytest or CI.
---

# Set up a monorepo

In a repository with several Python projects, give each project its own `architecture.py`, next to its own code. Each file then describes one project, and each team owns its rules.

```text
repo/
├── services/
│   ├── orders/
│   │   ├── architecture.py
│   │   └── src/orders/...
│   └── billing/
│       ├── architecture.py
│       └── src/billing/...
└── pyproject.toml
```

```python title="services/orders/architecture.py"
from archetype import imports, rule


@rule("orders-api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("orders.api").must_not_import("orders.db")
```

## Check one project at a time

Pass the project's folder to `archetype check`. Archetype finds the `src/` layout inside it, and reports paths relative to that folder:

```console
$ archetype check services/orders
General
=======
  ✗ orders-api-must-not-import-db
    - src/orders/api/routes.py:1
        imports orders.db.session
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.

$ archetype check services/billing
General
=======
  ✓ billing-api-must-not-import-db
  1 passed, 0 failed
Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules.
```

Running `archetype check .` at the repository root looks for `repo/architecture.py`, and fails with `architecture.py not found` if there isn't one. If you do put an `architecture.py` at the root while the code imports its modules from a plain subfolder, such as `from app.models import User` for code in `backend/app/`, archetype stops with an error that names that folder (`archetype check backend`) instead of checking rules against imports it cannot resolve. See [troubleshooting](faq.md#error-n-imports-of-the-projects-own-modules-did-not-resolve). Each project's configuration (`archetype.toml` or `[tool.archetype]`) is also read from that project's folder.

Give rules names that include the project, such as `orders-api-must-not-import-db`. Names then stay unique in combined reports, SARIF files and baselines.

## Check every project with pytest

With archetype installed, one `pytest` run at the repository root collects every `architecture.py` and checks each against its own project:

```console
$ pytest
.F
FAILED services/orders/architecture.py::orders-api-must-not-import-db - Rule ...
1 failed, 1 passed
```

If your pytest configuration sets `testpaths`, add the `architecture.py` files to it, or pytest won't collect them. See [Pytest](integrations.md#pytest).

## Check every project in CI

With the GitHub Action, add one step per project and set `path`:

```yaml
- uses: MossabArektout/archetype-py@v0.7.1
  with:
    path: services/orders

- uses: MossabArektout/archetype-py@v0.7.1
  with:
    path: services/billing
    checkout: false
```

The second step sets `checkout: false` because the first one already checked out the repository. For many projects, a [matrix](https://docs.github.com/en/actions/using-jobs/using-a-matrix-for-your-jobs) over the project folders does the same with one step.

In other CI systems, run one `archetype check <folder>` per project. Each command exits with `1` on its own failures, so the job fails if any project fails.

## Rules shared between projects

When several projects follow the same conventions, write the rules once as a Python package and pull them into each `architecture.py` with `use()`. See [Shared, inheritable rule packs](rules.md#shared-inheritable-rule-packs).

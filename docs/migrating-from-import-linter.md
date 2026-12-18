---
seo_title: 'import-linter Alternative: Migrating to archetype'
description: >-
  Translate import-linter contracts into archetype rules one by one, and see an honest comparison of where the two Python tools differ.
---

# Coming from import-linter

[import-linter](https://github.com/seddonym/import-linter) and archetype solve the same problem: they check imports in a Python codebase against rules you declare. import-linter declares contracts in INI or TOML; archetype declares rules as Python functions. This page translates each contract type, and says where the two tools differ.

It was written against import-linter 2.16.

## Contract by contract

| import-linter contract | archetype rule | Differences |
|---|---|---|
| `forbidden` | `imports(src).must_not_depend_on(target)` | Both follow indirect imports. For direct imports only (`allow_indirect_imports = True`), use `must_not_import(target)`. |
| `layers` | `layers([...]).are_ordered(indirect=True)` | With `indirect=True`, archetype also follows chains through modules outside the layers, like import-linter. Without it, only direct imports are checked. |
| `independence` | `independent([...], indirect=True)` | With `indirect=True`, archetype also follows chains through modules outside the packages, like import-linter. Without it, only direct imports are checked. |
| `protected` | `module(protected).only_imported_within(parent)` | Takes one allowed parent instead of a list of allowed importers. See [Protected modules](#protected-modules). |
| `acyclic_siblings` | No built-in rule | `no_cycles()` finds cycles between modules, not between packages. The [package cycle check](custom-checks.md#no-cycles-between-packages) in the cookbook covers it. |
| Custom contract types | Custom checks | A plain `@rule` function. See [Writing custom checks](custom-checks.md). |

Module names use the same wildcards in both tools: `*` matches one name, and `**` matches any number of names. In archetype, a pattern like `myapp.api` also matches everything beneath it, like import-linter's default `as_packages = True`.

### Forbidden

=== "import-linter"

    ```toml
    [[tool.importlinter.contracts]]
    name = "API does not use the database"
    type = "forbidden"
    source_modules = ["myapp.api"]
    forbidden_modules = ["myapp.db"]
    ```

=== "archetype"

    ```python
    from archetype import imports, rule


    @rule("api-does-not-use-the-database")
    def api_does_not_use_the_database() -> None:
        imports("myapp.api").must_not_depend_on("myapp.db")
    ```

`must_not_depend_on()` reports each violation with the full chain, such as `myapp.api.users → myapp.services.auth → myapp.db.session`.

### Layers

=== "import-linter"

    ```toml
    [[tool.importlinter.contracts]]
    name = "Layers"
    type = "layers"
    layers = [
        "myapp.api",
        "myapp.services",
        "myapp.db",
    ]
    ```

=== "archetype"

    ```python
    from archetype import rule
    from archetype.rules import layers


    @rule("layers")
    def layered() -> None:
        layers([
            "myapp.api",
            "myapp.services",
            "myapp.db",
        ]).are_ordered(indirect=True)
    ```

Both list layers from highest to lowest. For each `containers` entry in import-linter, write the layer list once per container, or loop over them in the rule function. archetype also has `are_adjacent()`, which allows imports only to the layer directly below.

`indirect=True` reports chains that pass through modules outside the layers, such as `myapp.db → myapp.utils → myapp.api`. A chain through another layer is already reported as that layer's own direct import. See [Indirect imports](rules.md#indirect-imports).

### Independence

=== "import-linter"

    ```toml
    [[tool.importlinter.contracts]]
    name = "Features are independent"
    type = "independence"
    modules = ["myapp.billing", "myapp.orders", "myapp.shipping"]
    ```

=== "archetype"

    ```python
    from archetype import rule
    from archetype.rules import independent


    @rule("features-are-independent")
    def features_are_independent() -> None:
        independent(["myapp.billing", "myapp.orders", "myapp.shipping"], indirect=True)
    ```

### Protected modules

import-linter's `protected` contract takes a list of allowed importers. archetype's `only_imported_within()` takes one parent pattern: modules outside it may not import the protected package. The protected package's own modules may always import each other.

```python
from archetype import rule
from archetype.rules import module


@rule("core-internals-are-private")
def core_internals_are_private() -> None:
    # Only modules in myapp.core may import myapp.core.internal.
    module("myapp.core.internal").only_imported_within("myapp.core")
```

If the allowed importers don't share a parent, write a [custom check](custom-checks.md) with `project.importers_of(module)`.

## Options

| import-linter option | In archetype |
|---|---|
| `root_package` / `root_packages` | Not needed. archetype detects flat, `src/` and monorepo layouts. Run `archetype doctor .` to see what it found. |
| `ignore_imports` | `allow=[Allow("myapp.api.health", "myapp.db.ping", reason="...")]` on the rule. A reason is required. See [allowing specific imports](rules.md#allowing-specific-imports). |
| `unmatched_ignore_imports_alerting` | Always on: an `Allow` that matches no import the rule reports is a warning ("stale exception"), and fails the run with `--strict`. A rule whose pattern matches no modules is also a warning, with suggestions. |
| `include_external_packages` | Not needed: name the package in the rule, as in `imports("myapp.domain").must_not_import("sqlalchemy")`. See [third-party packages](rules.md#third-party-and-standard-library-packages). |
| `exhaustive` (layers) | No equivalent. |
| `broken_contract_guidance` | No equivalent. Name the rule after what it protects, and keep the reason in a comment or docstring. |
| `as_packages = False` | No equivalent: a pattern always includes the module's descendants. |
| Contract `name` | The name passed to `@rule(...)`. |

## Running it

| import-linter | archetype |
|---|---|
| `lint-imports` | `archetype check .` |
| `lint-imports --contract <id>` | `pytest -k <rule-name>`, or put rules in a `group()` and run `archetype check . --group <name>` |
| Cache in `.import_linter_cache` | Cache in `.archetype_cache` |

## When to choose which

Choose **import-linter** if you need:

- exhaustive layer contracts, or layer and independence contracts that include third-party packages,
- a tool with a longer track record: it has been developed since 2019.

Choose **archetype** if you want:

- rules and custom checks as Python functions, in the same file,
- checks beyond imports: [naming](rules.md#all-checks), [public APIs](rules.md#public-api-enforcement) through `__all__`, and [deprecated modules](rules.md#deprecating-a-module) with a sunset date,
- gradual adoption: [baselines](adopting.md), [changed-files mode](adopting.md#3-run-it-in-ci-from-day-one), and `@since` / `@escalate` dates,
- generated rules from your current code with `archetype init . --infer`,
- SARIF output and inline pull request annotations.

The two can run side by side while you move contracts over one at a time.

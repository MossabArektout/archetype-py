---
seo_title: 'import-linter Alternative: Migrating to archetype'
description: >-
  Translate import-linter contracts into archetype rules with one command or by hand, and compare what each Python tool supports, checked against both tools.
---

# Coming from import-linter

[import-linter](https://github.com/import-linter/import-linter) and archetype solve the same problem: they check imports in a Python codebase against rules you declare. import-linter declares contracts in INI or TOML; archetype declares rules as Python functions. `archetype migrate import-linter` translates your contracts in one step. This page explains what it writes, translates each contract type by hand, and compares what the two tools support.

!!! info "How this page was checked"

    It was written against import-linter 2.18 (with grimp 3.21) and its [documentation](https://import-linter.readthedocs.io/en/stable/). Each statement about how the tools check imports was tested by running both on the same small projects. Where a statement rests on documentation or source code alone, the page links to it. Neither tool's speed was measured, so the page makes no performance claims.

## Translate your contracts automatically

Run this at the project root:

```bash
archetype migrate import-linter
```

It reads the configuration import-linter itself would read, the first of `setup.cfg`, `.importlinter`, `pyproject.toml` and `importlinter.toml` that configures it ([import-linter's search order](https://import-linter.readthedocs.io/en/stable/get_started/configure/)), and writes `architecture.py` next to it. If `architecture.py` already exists, it asks before replacing it.

| Option | Effect |
|---|---|
| `--config FILE` | Read another file. A `.toml` file can hold the configuration in a `[tool.importlinter]` table or at its top level; any other file is read as INI. |
| `--dry-run` | Print the generated `architecture.py` instead of writing it. |

What it writes:

- **One rule per `forbidden` contract**, named after it. With several source or forbidden modules, the rule loops over the pairs, skips a module paired with itself and collects violations from every pair. Each pair keeps only the exceptions it uses. Run this rule with `archetype check . --rule "<contract name>"`.
- **Other contracts** use the [translations below](#contract-by-contract). When a `layers` or `protected` contract needs several calls, each gets its own rule inside a `group()` named after the contract. Run them together with `archetype check . --group "<contract name>"`.
- **`ignored_imports` and `allowed_imports` become [`Allow` exceptions](rules.md#allowing-specific-imports)**, with a reason that says where they came from. Replace it with the real reason. archetype reports an exception that a rule never uses as stale, so each rule gets only the exceptions it uses on today's code. An ignored import that no rule uses is listed in a comment instead.
- **Contracts it cannot translate stay as comments**, with the reason and the contract's options, so you can write the rule yourself. These are `acyclic_siblings`, `private_modules`, custom contract types, and contracts whose layers, independent modules or protected modules are third-party packages.
- **Differences become comments above the rule**, such as `exhaustive = true`, `as_packages = false`, or an exception that allows more than the ignored import it came from (see [Exceptions](#exceptions)). `broken_contract_guidance` is kept as a comment too.

Then the new rules run once against your code, and the command reports what it did:

```text
Read 3 import-linter contracts from pyproject.toml.
Wrote ./architecture.py: 2 rules for 2 contracts.

Not translated (1), kept as comments in the file:
  "No sibling cycles" (acyclic_siblings): archetype has no built-in check for cycles between sibling packages (no_cycles() checks modules). The cookbook has one to adapt: https://archetype-py.com/custom-checks/#no-cycles-between-packages

Checked against your code: 1 passing, 1 failing.
  failing: API does not use the database (3 violations)
Run archetype check . to see each violation. Fix them, adjust the rules to your layout, or mark a rule @warn while you migrate.
```

For a `forbidden` contract like this:

```toml
[[tool.importlinter.contracts]]
name = "API does not use the database"
type = "forbidden"
source_modules = ["myapp.api"]
forbidden_modules = ["myapp.db"]
ignored_imports = ["myapp.api.health -> myapp.db.ping"]
```

it writes:

```python
@rule("API does not use the database")
def api_does_not_use_the_database() -> None:
    imports("myapp.api").must_not_depend_on(
        "myapp.db",
        allow=[
            Allow("myapp.api.health", "myapp.db.ping", reason="Known violation, carried over from import-linter ignored_imports."),
        ],
    )
```

A few translations are worth knowing about when you read the result:

- **Wildcards.** import-linter treats every module a wildcard matches as a package, but an archetype wildcard pattern matches only the modules it names. So `myapp.*` is written as `myapp.*.**`, which also covers the modules beneath each match.
- **Containers.** Literal containers are written out one by one. Wildcard containers, such as `myapp.*`, are expanded to the packages that exist today, with a comment: add new ones by hand. Optional layers, such as `(medium)`, are left out of the containers that don't have them.
- **Layers with several modules.** A line such as `myapp.blue | myapp.green` becomes one `layers()` rule per module on that line, plus an `independent([...])` rule for the modules separated by `|`. An import between two other layers is then reported by each of those `layers()` rules.
- **Independence with wildcards** is expanded when the rule runs, with `current_project().modules("myapp.*")`, so a new package is covered.

The translation keeps import-linter's checks, with the differences listed below. It is not exact: compare the results of both tools before you remove the import-linter configuration. They can run side by side.

## Contract by contract

"Same" below means both tools reported the same imports on the test projects. A violation can still be reported in a different shape: for an indirect import into a package, archetype reports one violation for each module it reaches, such as both `myapp.db` (its `__init__.py`) and `myapp.db.session`, where import-linter reports one chain.

| import-linter contract | archetype | Support |
|---|---|---|
| [`forbidden`](https://import-linter.readthedocs.io/en/stable/contract_types/forbidden/) | `imports(src).must_not_depend_on(target)` | **Same**, indirect imports included. With `allow_indirect_imports = True`, use `must_not_import(target)`: direct imports only, in both. For indirect imports, archetype also follows the `__init__.py` of every package above an imported submodule (matching Python's import execution), whereas import-linter does not, so a passing contract can fail after migrating. Imports inside a package that is both a source and a forbidden package are allowed by import-linter; `archetype migrate` adds an `Allow` for them. |
| [`layers`](https://import-linter.readthedocs.io/en/stable/contract_types/layers/) | `layers([...]).are_ordered(indirect=True)` | **Same** for layers with one module each, including chains through modules outside the layers (with the same `__init__.py` difference for indirect chains). **Partial** for the rest: see [Layers](#layers). |
| [`independence`](https://import-linter.readthedocs.io/en/stable/contract_types/independence/) | `independent([...], indirect=True)` | **Same** for your own packages, chains included (with the same `__init__.py` difference for indirect chains). **Not supported** for third-party packages, which import-linter accepts. |
| [`protected`](https://import-linter.readthedocs.io/en/stable/contract_types/protected/) | `module(protected).only_imported_within(*importers)` | **Same** for your own packages: direct imports only, in both. **Not supported** for third-party packages, which import-linter accepts. |
| [`acyclic_siblings`](https://import-linter.readthedocs.io/en/stable/contract_types/acyclic_siblings/) | No built-in rule | **Not supported.** `no_cycles(pattern)` finds cycles between modules, which is a different check. The [package cycle check](custom-checks.md#no-cycles-between-packages) in the cookbook covers one level of siblings. |
| [`private_modules`](https://import-linter.readthedocs.io/en/stable/contract_types/private_modules/) | No built-in rule | **Not supported.** Protect each private module with `module(...).only_imported_within(parent)`, or write a [custom check](custom-checks.md). |
| [Custom contract types](https://import-linter.readthedocs.io/en/stable/custom_contract_types/) | [Custom checks](custom-checks.md) | **Works differently.** import-linter's are Python classes registered in the configuration; archetype's are `@rule` functions next to the other rules. Neither runs the other's. |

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

`must_not_depend_on()` reports each violation with the full chain, such as `myapp.api.users → myapp.services.auth → myapp.db.session`. Both tools also accept third-party packages as forbidden modules; import-linter needs `include_external_packages = True` for that.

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

Both list layers from highest to lowest. `indirect=True` reports chains that pass through modules outside the layers, such as `myapp.db → myapp.utils → myapp.api`. A chain through another layer, such as `myapp.db → myapp.services → myapp.api`, is reported as its two direct imports by both tools. See [Indirect imports](rules.md#indirect-imports).

What the `layers` contract has that `layers()` does not:

| import-linter | archetype |
|---|---|
| `containers` | **Partial.** Write one `layers()` call per container, each in its own rule: a call stops its rule at the first failure, so later calls in the same rule would not run. |
| Optional layers, `(medium)` | **Not supported.** A layer pattern that matches no module makes the rule warn, not fail. import-linter fails a contract when a layer that is not optional is missing. |
| Several modules in one layer (`a \| b`, `a : b`) | **Partial.** Write one `layers()` rule per module of that layer, plus an `independent([...])` rule for modules separated by `\|`. An import between two other layers is then reported by each `layers()` rule. |
| `exhaustive`, `exhaustive_ignores` | **Not supported.** |
| Third-party packages as layers | **Not supported.** import-linter accepts them with `include_external_packages = True`. |

archetype's `are_adjacent()` allows imports only to the layer directly below, which import-linter's `layers` contract does not check. See [strict layering](rules.md#strict-layering-no-skipping).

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

Without `indirect=True`, archetype checks direct imports only.

### Protected modules

import-linter's `allowed_importers` become the arguments of `only_imported_within()`: modules outside all of them may not import the protected package. The protected package's own modules may import each other in both tools.

=== "import-linter"

    ```toml
    [[tool.importlinter.contracts]]
    name = "Core internals are private"
    type = "protected"
    protected_modules = ["myapp.core.internal"]
    allowed_importers = ["myapp.core", "myapp.workers"]
    ```

=== "archetype"

    ```python
    from archetype import rule
    from archetype.rules import module


    @rule("core-internals-are-private")
    def core_internals_are_private() -> None:
        module("myapp.core.internal").only_imported_within("myapp.core", "myapp.workers")
    ```

## Module names and wildcards

Both tools use `*` for one name and `**` for any number of names, but they match differently:

| | import-linter | archetype |
|---|---|---|
| A name without wildcards, such as `myapp.api` | The module and everything beneath it, unless `as_packages = False` ([forbidden](https://import-linter.readthedocs.io/en/stable/contract_types/forbidden/), [protected](https://import-linter.readthedocs.io/en/stable/contract_types/protected/)) | The module and everything beneath it, always |
| A wildcard, such as `myapp.*` | Each matching module, and everything beneath them, unless `as_packages = False` | Only the matching modules. Write `myapp.*.**` to include what is beneath them |
| Part of a name, such as `myapp.api_*` | Rejected: "A wildcard can only replace a whole module" | Accepted |
| In `ignored_imports` | Only the modules named | Same as everywhere else: a name without wildcards also covers the modules beneath it |
| In `layers` | Not allowed | Allowed |

## Exceptions

| import-linter | archetype |
|---|---|
| `ignored_imports` (called `ignore_imports` before 2.18) | `allow=[Allow("myapp.api.health", "myapp.db.ping", reason="...")]` on the rule. A reason is required. **Works differently:** `Allow("myapp.api", "myapp.db")` also allows `myapp.api.views → myapp.db.session`, which import-linter's `myapp.api -> myapp.db` does not. Use the full module names, or wildcards, to allow only what you mean. See [allowing specific imports](rules.md#allowing-specific-imports). |
| `allowed_imports` (forbidden contracts) | `Allow` too. archetype has one kind of exception; say in the reason whether it is a design choice or debt. |
| `unmatched_ignored_imports_alerting` | **Works differently.** import-linter fails by default when an ignored import matches no import in the graph (`error`; `warn` and `none` are options). archetype warns when an `Allow` matches no import *the rule reports* ("stale exception"), and fails the run only with `--strict`. This can't be turned off per rule. |

## Other options

| import-linter option | In archetype |
|---|---|
| `root_package` / `root_packages` | Not needed. archetype finds the packages itself, in flat, `src/` and monorepo layouts, or reads `packages` from [Configuration](configuration.md). Run `archetype doctor .` to see what it found. import-linter requires the root packages to be [importable](https://import-linter.readthedocs.io/en/stable/get_started/configure/). |
| `include_external_packages` | Not needed for the checks that support third-party packages: `must_not_import()`, `must_not_depend_on()` and `must_only_import_from(allow_external=[...])`. See [third-party packages](rules.md#third-party-and-standard-library-packages). |
| `exclude_type_checking_imports` | **Opposite default.** import-linter checks imports under `if TYPE_CHECKING:` unless this is `True`; archetype skips them unless `include_type_checking_imports = true`. See [Configuration](configuration.md#include_type_checking_imports). |
| `as_packages = False` | **Partial.** A wildcard pattern matches only the modules it names, but a name without wildcards always includes what is beneath it. |
| `broken_contract_guidance` | **Not supported.** Name the rule after what it protects, and keep the guidance in a comment or docstring. |
| Contract `name` and `id` | The name passed to `@rule(...)`. |

## Running it

| import-linter | archetype |
|---|---|
| `lint-imports` | `archetype check .` |
| `lint-imports --contract <id>` (can be repeated) | `archetype check . --rule <name>` (can be repeated), or `--group <name>` for the rules in one `group()`. |
| Several configuration files in one run | Not supported: one `architecture.py` per run. Run `archetype check path/to/project` once per project. |
| Cache in `.import_linter_cache`, `--cache-dir`, `--no-cache` | Cache in a `.archetype_cache/` folder that ignores itself in Git, the `ARCHETYPE_CACHE_DIR` environment variable, `--no-cache` |

## Feature comparison

Built-in capabilities only: both tools can be extended with custom code. ✅ supported, ◐ partly, — not supported.

| Capability | import-linter 2.18 | archetype |
|---|---|---|
| Forbidden imports, direct and indirect | ✅ | ✅ |
| Ordered layers, direct and indirect | ✅ | ✅ |
| Layers with containers, optional layers, several modules per layer | ✅ | ◐ [by hand](#layers) |
| Exhaustive layers | ✅ | — |
| Imports only to the layer directly below | — | ✅ `are_adjacent()` |
| Independent packages | ✅ | ✅ |
| Protected packages, several allowed importers | ✅ | ✅ |
| Third-party packages as forbidden imports | ✅ | ✅ |
| Third-party packages in layers, independence and protected contracts | ✅ | — |
| List what a package may import (allow-list) | — | ✅ [`must_only_import_from()`](rules.md#all-checks) |
| Private (`_name`) modules | ✅ `private_modules` | — |
| Cycles | ✅ between siblings, package by package | ✅ between modules, `no_cycles()` |
| Import depth, fan-in and fan-out limits | — | ✅ [Limits](rules.md#import-depth-and-coupling-limits) |
| Imports only through a package's `__all__` | — | ✅ [`public_api()`](rules.md#public-api-enforcement) |
| Deprecated modules with a sunset date | — | ✅ [`deprecated()`](rules.md#deprecating-a-module) |
| Class naming and required functions | — | ✅ [All checks](rules.md#all-checks) |
| Custom checks | ✅ contract classes | ✅ `@rule` functions |
| Exceptions with a required reason | — | ✅ |
| Exceptions marked as design or debt | ✅ `allowed_imports` / `ignored_imports` | — |
| Baselines, changed-files mode, dated rollout (`@since`, `@escalate`) | — | ✅ [Adopting](adopting.md) |
| Generate rules from the current code | — | ✅ `archetype init . --infer` |
| Output formats | Text | Text, JSON, SARIF, GitHub annotations ([Reports](reports.md)) |
| Import graph export | ✅ `import-linter drawgraph` (DOT) | ✅ `archetype graph` (Mermaid, JSON, DOT, HTML) |
| Interactive graph view | ✅ `import-linter explore`, a local web app, with the `ui` extra ([UI](https://import-linter.readthedocs.io/en/stable/ui/)) | ✅ `archetype graph --format html`, an offline page with search and import details ([graph export](reports.md#import-graph-export)) |
| Rules run as pytest tests | — | ✅ pytest plugin |
| First release | 2019-01-27 ([PyPI](https://pypi.org/project/import-linter/#history)) | 2026-05-09 ([PyPI](https://pypi.org/project/archetype-py/#history)) |

The features of import-linter in this table come from its [documentation](https://import-linter.readthedocs.io/en/stable/) and from the commands of its 2.18 release (`lint-imports`, `import-linter lint`, `explore` and `drawgraph`). The two tools can run side by side while you move contracts over one at a time.

---
seo_title: 'Tach Alternative: Migrating to archetype'
description: >-
  Translate Tach module boundaries from tach.toml into archetype rules written in Python, and see where the two tools differ.
---

# Coming from Tach

[Tach](https://github.com/tach-org/tach) declares modules and their allowed dependencies in `tach.toml`, and checks them with a fast engine written in Rust. archetype declares rules as Python functions in `architecture.py`. This page translates Tach's configuration, and says where the two tools differ.

It was written against Tach 0.35.

## Configuration, key by key

| Tach | archetype | Notes |
|---|---|---|
| `[[modules]]` with `depends_on = [...]` | `imports(path).must_only_import_from(path, *depends_on)` | List the module itself among the allowed targets, so its internal imports pass. |
| `cannot_depend_on = [...]` | `imports(path).must_not_import(target)` | One call per forbidden target. Use `must_not_depend_on()` to also catch indirect imports. |
| `layers = [...]` with `layer = "..."` per module | `layers([...]).are_ordered()` | Both list layers from highest to lowest. |
| A closed layer (`{ name = "...", closed = true }`) | `layers([...]).are_adjacent()` | `are_adjacent()` closes every layer at once: each may import only the layer directly below. |
| `visibility = [...]` | `module(path).only_imported_within(parent)` | Takes one parent pattern. See [Protected modules](migrating-from-import-linter.md#protected-modules). |
| `[[interfaces]]` with `expose = [...]` | `public_api(package).enforce()` | archetype reads the package's `__all__` instead of a list of regular expressions. |
| `utility = true` | Add the module to each rule's allowed list | No global "everyone may import this" flag. |
| `unchecked = true` | Leave the module out of your rules, or [exclude](excluding-code.md) it | |
| `forbid_circular_dependencies = true` | `no_cycles(pattern)` | |
| `exclude = [...]` | `exclude = [...]` in `archetype.toml` | Different pattern syntax. See [Configuration](configuration.md#exclude). |
| `ignore_type_checking_imports` | `include_type_checking_imports` in `archetype.toml` | The opposite name with the same default: both tools skip imports under `if TYPE_CHECKING:` unless configured otherwise. |
| `source_roots`, `root_module` | Not needed | archetype detects flat, `src/` and monorepo layouts. Run `archetype doctor .` to check. |

### Example

=== "Tach"

    ```toml title="tach.toml"
    layers = ["api", "services", "data"]

    [[modules]]
    path = "myapp.api"
    layer = "api"

    [[modules]]
    path = "myapp.services"
    layer = "services"
    depends_on = ["myapp.utils"]

    [[modules]]
    path = "myapp.data"
    layer = "data"

    [[modules]]
    path = "myapp.utils"
    utility = true
    ```

=== "archetype"

    ```python title="architecture.py"
    from archetype import imports, rule
    from archetype.rules import layers


    @rule("layers")
    def layered() -> None:
        layers(["myapp.api", "myapp.services", "myapp.data"]).are_ordered()


    @rule("services-depend-on-data-and-utils")
    def services_dependencies() -> None:
        imports("myapp.services").must_only_import_from(
            "myapp.services", "myapp.data", "myapp.utils"
        )
    ```

In Tach, a module may import lower layers without declaring them. With `must_only_import_from()`, list the lower layers too, as `myapp.data` is above.

## Commands

| Tach | archetype |
|---|---|
| `tach check` | `archetype check .` |
| `tach init`, `tach mod`, `tach sync` | `archetype init . --infer` writes rules from your current imports |
| `tach show` | `archetype graph .` (Mermaid, JSON, DOT or HTML; `--focus` and `--collapse-to` for large graphs) |
| `tach install pre-commit` | `archetype install-hook .`, or the [pre-commit hook](integrations.md#pre-commit-hook) |
| `tach check-external` | No equivalent |
| `tach test` | No equivalent |

## When to choose which

Choose **Tach** if you need:

- the fastest checks on a very large codebase, from its Rust engine,
- an interactive editor for module boundaries (`tach mod`),
- checks of third-party dependencies against `pyproject.toml` or `requirements.txt` (`tach check-external`),
- test impact analysis (`tach test`).

Choose **archetype** if you want:

- rules and custom checks as Python functions; Tach is configured in TOML only,
- checks beyond imports: [naming](rules.md#all-checks), and [deprecated modules](rules.md#deprecating-a-module) with a sunset date,
- gradual adoption: [baselines](adopting.md), [changed-files mode](adopting.md#3-run-it-in-ci-from-day-one), and `@since` / `@escalate` dates,
- SARIF output and inline pull request annotations,
- rules that run as tests in your existing pytest suite.

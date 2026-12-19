---
seo_title: 'Tach Alternative: Migrating to archetype'
description: >-
  Translate Tach module boundaries from tach.toml into archetype rules written in Python, and compare what each tool supports, checked against both tools.
---

# Coming from Tach

[Tach](https://github.com/tach-org/tach) declares modules and their allowed dependencies in `tach.toml`, and checks them with an engine written in Rust. archetype declares rules as Python functions in `architecture.py`. This page translates Tach's configuration and compares what the two tools support. There is no automatic translation for Tach.

!!! info "How this page was checked"

    It was written against Tach 0.35.3 and its [documentation](https://docs.gauge.sh/). The example and the statements about how Tach checks imports were tested by running Tach and archetype on the same small projects. Where a statement rests on documentation alone, the page links to it. Neither tool's speed was measured, so the page makes no performance claims.

## Configuration, key by key

| Tach | archetype | Support |
|---|---|---|
| `[[modules]]` with `depends_on = [...]` | `imports(path).must_only_import_from(path, *depends_on)` | **Same idea.** List the module itself among the allowed targets, so its internal imports pass. Tach also lets a module import lower [layers](https://docs.gauge.sh/usage/layers/) without listing them; `must_only_import_from()` doesn't, so list them too. |
| `depends_on = [{ path = "...", deprecated = true }]` | — | **Not supported.** Tach shows each import of a [deprecated dependency](https://docs.gauge.sh/usage/deprecate/) without failing. The closest is a `must_not_import()` rule marked `@warn`, or `deprecated()` with a sunset date for a module everyone should stop importing. |
| `cannot_depend_on = [...]` | `imports(path).must_not_import(target)` | **Same.** One call per forbidden target. Use `must_not_depend_on()` to also catch indirect imports. |
| `depends_on_external`, `cannot_depend_on_external` | `must_only_import_from(..., allow_external=[...])`, `must_not_import("package")` | **Same idea.** See [third-party packages](rules.md#third-party-and-standard-library-packages). |
| `layers = [...]` with `layer = "..."` per module | `layers([...]).are_ordered()` | **Same.** Both list layers from highest to lowest. |
| A closed layer, `{ name = "...", closed = true }` | `layers([...]).are_adjacent()` | **Partial.** Tach closes the layers you mark; `are_adjacent()` closes every layer at once: each may import only the layer directly below. |
| `visibility = [...]` | `module(path).only_imported_within(*visibility)` | **Same result.** Tach reports a dependency outside the visibility list as a configuration error; archetype reports the import. See [Protected modules](migrating-from-import-linter.md#protected-modules). |
| `[[interfaces]]` with `expose = [...]` | `public_api(package).enforce()` | **Works differently.** Tach matches the imported names against the regular expressions in `expose`; archetype reads the package's `__all__`. |
| `utility = true` | Add the module to each rule's allowed list | **Partial.** There is no global "everyone may import this" flag. |
| `unchecked = true` | Leave the module out of your rules, or [exclude](excluding-code.md) it | **Same idea.** |
| `forbid_circular_dependencies = true` | No built-in rule | **Works differently.** Tach reports a cycle between its modules in their dependencies, even when no Python modules import each other in a loop. `no_cycles(pattern)` checks cycles between Python modules, which is a different check. The [package cycle check](custom-checks.md#no-cycles-between-packages) in the cookbook is closer. |
| `# tach-ignore` comments | `allow=[Allow(...)]` on the rule | **Works differently.** Tach ignores an import with a [comment on the import](https://docs.gauge.sh/usage/tach-ignore/), with a reason that `rules.require_ignore_directive_reasons` can make required. archetype has no inline comments: exceptions are listed in the rule, with a required reason. |
| `exclude = [...]` | `exclude = [...]` in `archetype.toml` | **Same idea.** Different pattern syntax. See [Configuration](configuration.md#exclude). |
| `ignore_type_checking_imports` | `include_type_checking_imports` in `archetype.toml` | **Same default.** Both tools skip imports under `if TYPE_CHECKING:` unless configured otherwise. |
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
| `tach check --output json` | `archetype check . --format json` |
| `tach init`, `tach mod`, `tach sync` | `archetype init . --infer` writes rules from your current imports |
| `tach show` (DOT, Mermaid, or a remote web viewer) | `archetype graph .` (Mermaid, JSON, DOT or HTML; `--focus` and `--collapse-to` for large graphs) |
| `tach report`, `tach map` | No equivalent. [Custom checks](custom-checks.md) can read the import graph. |
| `tach install pre-commit` | `archetype install-hook .`, or the [pre-commit hook](integrations.md#pre-commit-hook) |
| `tach check-external` | No equivalent |
| `tach test` | No equivalent |
| `tach server` (language server) | No equivalent |

## Feature comparison

Built-in capabilities only. ✅ supported, ◐ partly, — not supported.

| Capability | Tach 0.35.3 | archetype |
|---|---|---|
| Allowed and forbidden dependencies between modules | ✅ | ✅ |
| Layers | ✅ closed layers per layer | ✅ `are_adjacent()` for all layers |
| Interfaces | ✅ regular expressions in `expose` | ✅ through `__all__` |
| Deprecated dependencies | ✅ reported without failing | ◐ `@warn` rules; `deprecated()` with a sunset date |
| Inline ignore comments | ✅ `tach-ignore` | — |
| Exceptions listed with the rule, not in the code | — | ✅ `Allow`, with a required reason |
| Third-party imports checked against `pyproject.toml` or `requirements.txt` | ✅ `tach check-external` | — |
| Third-party packages in import rules | ✅ `depends_on_external` | ✅ [third-party packages](rules.md#third-party-and-standard-library-packages) |
| Rules written as Python functions, custom checks | — (TOML) | ✅ |
| Naming conventions, import depth and fan-in limits | — | ✅ [All checks](rules.md#all-checks) |
| Generate or update the configuration from the code | ✅ `tach sync`, `tach mod` (interactive) | ✅ `archetype init . --infer` |
| Baselines, changed-files mode, dated rollout | — | ✅ [Adopting](adopting.md) |
| Output formats | Text, JSON | Text, JSON, SARIF, GitHub annotations |
| Run only the tests affected by a change | ✅ `tach test` | — |
| Language server for editors | ✅ `tach server` | — |
| Rules run as pytest tests | — | ✅ pytest plugin |

The Tach features in this table come from its [documentation](https://docs.gauge.sh/) and from the commands and configuration of its 0.35.3 release.

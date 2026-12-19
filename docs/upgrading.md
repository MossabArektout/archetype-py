# Upgrading archetype

archetype is in beta (0.x), so a minor release can change behavior. This page lists the changes that can affect an existing setup, newest first. The [changelog](changelog.md) has everything else.

## How to upgrade

1. Pin the version you use, in your dev dependencies and in CI (`version:` for the [GitHub Action](integrations.md#github-actions)), so upgrades happen when you choose.
2. Upgrade, then run `archetype check .` locally.
3. If you use a [baseline](concepts.md#baselines) and old violations show up as new, the way a violation is located or worded has changed. Regenerate the baseline with `--write-baseline`, and review the diff before committing it.

## Stability

From 1.0 on, semantic versioning covers the surfaces below. Everything else is internal, and a minor release can change it.

What is covered:

- **CLI commands and flags.** The commands in `archetype --help` (`check`, `init`, `graph`, `doctor`, `trend`, `completion`, `install-hook`) and the options `archetype check --help` lists. Removing or renaming a command or flag, or changing what an existing option means, is a breaking change. Adding a command, a flag or a new accepted value is not.
- **Configuration keys.** The settings in [configuration](configuration.md), in both `archetype.toml` and a `[tool.archetype]` table: `packages`, `exclude`, `format`, `quiet`, `strict`, `group`, `workers`, `cache`, `include_type_checking_imports`, and the `[rules]` table.
- **JSON output.** Three shapes carry a `schema_version` of their own: the check report and the import graph export, both described in [reports](reports.md), and each record in the trend history file described in [trend reporting](usage.md#trend-reporting). Additions that do not break an existing reader keep the same version; a change to the shape of an existing field increments it.
- **The baseline file format**, written by `--write-baseline` and read by `--baseline`.
- **The Python API documented in [python-api](python-api.md)**: `archetype.run()`, the report and result objects it returns, and `load_project()`.

Everything else is internal: module layout, helpers whose names start with an underscore, the cached graph file, and anything that is not on this page. Importing internals keeps working until it doesn't.

When a feature is going away, it keeps working and warns with its replacement when you use it, for at least one minor release before it is removed. [The changelog](changelog.md) records what each release changed; the sections below say what you have to do about it.

## 0.7.0

- **Imports under `if TYPE_CHECKING:` are no longer checked.** They never run, so they no longer cause layer violations or import cycles. Violations that came only from type hints disappear. To keep checking them, set [`include_type_checking_imports = true`](configuration.md#include_type_checking_imports).
- **One violation per import statement.** Rules that flag a direct import report every line that imports the target, not only the first. Baselines keep suppressing the violations they recorded, and the extra lines show up as new violations. Review them, then regenerate the baseline if they're expected.
- **Reports use the violation's own target.** In JSON and SARIF, `target` for a transitive violation now names the module the chain reaches instead of `<unknown>`. A custom check that doesn't set `Violation.target` shows its own message in text output, and has `target: "<unknown>"` in JSON. Set `target` for violations about one import; see [Writing custom checks](custom-checks.md#make-the-report-readable).
- **`only_imported_within()` no longer reports a protected package importing its own submodules.** Those violations disappear, and their baseline entries become unused.
- **pytest applies `exclude` and `cache` from your configuration**, like `archetype check`. Rules that failed only under pytest because of excluded code now pass.
- **pytest checks each `architecture.py` against its own project.** Before, when one pytest run collected several `architecture.py` files, every rule ran against the project collected last. In a monorepo, results under pytest can change, and are now correct.
- **Custom checks have an official contract.** Read the project with `current_project()`, and return a list of `Violation` objects or call `fail()`. Existing rules that use `assert` keep working: built-in rules now raise `ArchitectureViolation`, which subclasses `AssertionError`.

- **`init.py` is an ordinary module.** Only `__init__.py` makes a package. A file named `init.py` used to be treated as its package's initializer.
- **Minimum dependency versions are declared:** `networkx>=3.0`, `click>=8.1` and `rich>=13.0`. pip upgrades older versions of these libraries when you install archetype.

New options that change nothing unless you use them: `indirect=True` on `are_ordered()` and `independent()`, and `allow_init_cycles=True` on `no_cycles()`.

## 0.6.0

No breaking changes.

- `no_cycles()` stops after 1,000 cycles and says so, instead of hanging on heavily tangled graphs. Graphs with fewer cycles report exactly the same violations, so baselines are unaffected.
- Import-cycle violations name the imported module in text output (`imports myapp.b`) instead of `imports <unknown>`. Only the text output changed.

## 0.5.0

- **JSON paths always use forward slashes.** On Windows, `--format json` used to write backslashes in the `file` field. Scripts that parse the JSON on Windows may need updating.

## 0.4.0

- **Rules whose patterns match no modules report a warning** instead of passing silently. Warnings don't change the exit code, but a typo in a pattern now shows up in the report.
- **Violations point to real files and lines.** Layer violations gained a file and line, cycle violations report a file and line instead of `<unknown>`, and transitive violations point to the first import in the chain. A baseline written with 0.3.x stores the old locations: regenerate it after upgrading.

## 0.3.0

- Baselines were introduced in this release, with `--write-baseline` and `--baseline`.

## 0.2.0

- **pytest item names include the group**: `architecture.py::<group>::<rule>` for rules inside a `group()`. Update any `-k` selections or CI filters that relied on the old names.
- The summary line counts warned and skipped rules, and text output is organized by group. Update scripts that parse the text output, or switch them to `--format json`.

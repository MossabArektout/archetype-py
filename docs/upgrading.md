# Upgrading archetype

archetype is in beta (0.x), so a minor release can change behavior. This page lists the changes that can affect an existing setup, newest first. The [changelog](changelog.md) has everything else.

## How to upgrade

1. Pin the version you use, in your dev dependencies and in CI (`version:` for the [GitHub Action](integrations.md#github-actions)), so upgrades happen when you choose.
2. Upgrade, then run `archetype check .` locally.
3. If you use a [baseline](concepts.md#baselines) and old violations show up as new, the way a violation is located or worded has changed. Regenerate the baseline with `--write-baseline`, and review the diff before committing it.

## Next release (unreleased)

- **Custom checks have an official contract.** Read the project with `current_project()`, and return a list of `Violation` objects or call `fail()`. See [Writing custom checks](custom-checks.md). Existing rules that use `assert` keep working: built-in rules now raise `ArchitectureViolation`, which subclasses `AssertionError`.
- **pytest checks each `architecture.py` against its own project.** Before, when one pytest run collected several `architecture.py` files, every rule ran against the project collected last. In a monorepo, results under pytest can change, and are now correct.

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

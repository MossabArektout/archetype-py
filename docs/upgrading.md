# Upgrading archetype

archetype is in beta (0.x), so a minor release can change behavior. This page lists the changes that can affect an existing setup, newest first. The [changelog](changelog.md) has everything else.

## How to upgrade

1. Pin the version you use, in your dev dependencies and in CI (for the [GitHub Action](integrations.md#github-actions), its tag pins it), so upgrades happen when you choose.
2. Upgrade, then run `archetype check .` locally.
3. If you use a [baseline](concepts.md#baselines) and old violations show up as new, the way a violation is located or worded has changed. Regenerate the baseline with `--write-baseline`, and review the diff before committing it.

## Stability policy

From 1.0, archetype follows [semantic versioning](https://semver.org/): a minor or patch release does not break the public API below. Only a major release can.

The public API is:

- The `archetype`, `archetype.rules` and `archetype.presets` modules: every name they export.
- The `architecture.py` decorator API: `@rule`, `group()`, `@warn`, `@skip`, `@since`, `@escalate` and `use()`.
- The CLI: its commands, flags and exit codes.
- The configuration keys in `archetype.toml` and `[tool.archetype]`.
- The JSON and SARIF report schemas. The JSON report's `schema_version` increments with every breaking change to it.
- The attributes of the import graph's edges (`file`, `line`, `kind` and `sites`), as custom checks read them through `current_project().graph`.

Everything else is internal and may change in any release, including `archetype.analysis.*`, `archetype.check` and every other module not listed above.

Before a public API is removed, it is deprecated: using it emits a `DeprecationWarning` for at least one minor release first. Python hides these warnings by default outside your own scripts; pytest shows them, and `python -W default::DeprecationWarning` shows them anywhere.

## 0.9.0

- **SARIF reports and GitHub annotations give paths from the repository root** when the checked project is a subfolder of a Git repository. `archetype check backend` used to report `app/api.py`; it now reports `backend/app/api.py`, so GitHub can match the file. GitHub code scanning may close existing alerts for these projects and open new ones. Paths in JSON reports and baselines are still relative to the project folder.
- **Only the repository's own `CODEOWNERS` file is used**, as on GitHub. A `CODEOWNERS` file inside a subproject is now ignored: move its entries to the one at the repository root, with paths from the root, such as `/backend/app/`. See [CODEOWNERS integration](integrations.md#codeowners-integration).
- **Some rule names change, so baselines may need to be written again.** Violations recorded under the old name show up as new. Run `archetype check . --write-baseline <file>` and review the diff if either applies to you:
    - A rule with two or more of `@warn`, `@since` and `@escalate` could be recorded under its Python function name. It now always has the name given to `@rule`.
    - `archetype migrate import-linter` writes one rule for a `forbidden` contract with several modules, instead of one per pair. This only matters if you generate `architecture.py` again; an existing file keeps working. Select the contract with `--rule "<contract name>"` instead of `--group`.
- **On Windows, archetype no longer expands wildcards, `~` or environment variables in its arguments.** `--exclude "gen/*"` now works as written. If your shell doesn't expand `~` either, as in `cmd.exe`, write the full path or use `%USERPROFILE%`. Otherwise `~` is taken as a folder name.

## 0.8.0

- **`archetype.load_project` and `archetype.registry` are deprecated.** They still work, but importing them from `archetype` now emits a `DeprecationWarning`, and they are no longer listed in `archetype.__all__` or the documentation. Instead of `load_project(path)`, use `archetype.run(path)` to check a project, or `archetype.Project.load(path)` with `archetype.using_project()` to load one; neither changes process-wide state. `registry` is internal: use `archetype.run()` to run a project's rules. See [Python API](python-api.md).
- **`archetype.ImportGraphBuildError` and `archetype.IncompleteAnalysisError` can be imported from `archetype`.** `archetype.run()` raises them when a file can't be read or parsed, or when most of the project's own imports don't resolve. Both are `ValueError` subclasses, so existing `except ValueError` code keeps working.
- **JSON reports give file paths relative to the project folder, and `schema_version` is now 3.** In `archetype check --format json` and `archetype.run(...).to_dict()`, a violation's or allowed import's `file` used to be an absolute path, such as `/home/runner/work/shop/shop/myapp/api.py`; it is now `myapp/api.py`, the same as in SARIF output, baselines and `archetype graph`. A file outside the project folder keeps its absolute path. Scripts that read the report and need an absolute path should join `file` to the project folder; scripts that check `schema_version == 2` need to accept 3. Baselines are not affected. See [Report formats](reports.md#json-report-contract).
- **`no_cycles()` reports each group of modules that import each other once**, instead of each cycle. A group with 40 cycles is now one violation, with the imports to remove. A baseline records the group by its modules, so it no longer breaks when the cycle shown changes. Cycle entries in an existing baseline don't match the new violations: regenerate the baseline with `--write-baseline`. To keep one violation per cycle, and your existing baseline entries, pass `report="cycles"`. See [import cycles](rules.md#import-cycles).
- **Some checks that passed without checking anything now fail.** Expect new failures if your project was affected; they were there before, but not reported:
    - Under pytest, rules that time out or return a failed `RuleResult` fail, as they do in `archetype check`. So do naming violations in a `src/` layout.
    - `classes_in()` and `functions_in()` check modules in `lib/` and nested `src/` folders.
    - A rule that uses `yield` or `async def`, or returns anything other than a list of `Violation` objects, a `RuleResult` or nothing, is reported as an error. That includes `return True`. See [Writing custom checks](custom-checks.md).
    - A project with no Python modules is an error in `archetype check` and `archetype.run()`, and a collection error in pytest.
- **`exclude` patterns are matched from the project root in `src/` layouts too**, as documented. Change `/myapp/legacy` to `/src/myapp/legacy`. Patterns without a leading `/`, such as `myapp/legacy`, work as before. A pattern that names `src` itself, such as `src/`, had no effect and now excludes the whole folder. See [`exclude`](configuration.md#exclude).
- **`--strict` fails when a package isn't analyzed.** When a repository has a `src/` or `lib/` folder, packages elsewhere, such as `backend/app` beside `tools/src`, may not be read. `archetype check` now warns about them. Run archetype on the folder that contains the package, or exclude it. `archetype doctor` lists them under `Not analyzed`.
- **`archetype.run()` raises `ValueError` when it has nothing to run**: an unknown `group`, or no rules. It used to return a passing report.
- **`archetype install-hook <folder>` installs the hook in the right place** when the folder isn't the repository root. It used to write it outside the repository, usually to a `.git/hooks/pre-commit` in a parent folder. If you ran it on a subfolder, run it again and delete that stray file.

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

---
seo_title: 'How archetype Builds and Checks a Python Import Graph'
description: >-
  How archetype parses your Python code without running it, builds a static import graph, checks it against your rules and reports each violation.
---

# How archetype works

This page explains what happens when you run `archetype check`, so you know what the results mean and why a rule passes or fails.

```mermaid
flowchart LR
    files["Python files"] -->|read and parse| importgraph["Import graph"]
    arch["architecture.py"] -->|register| rules["Rules"]
    importgraph --> run{"Run each rule"}
    rules --> run
    run --> report["Report: text, JSON, SARIF, annotations"]
    run --> exitcode["Exit code 0 or 1"]
```

1. **Find the code.** Archetype detects your project layout and the folders your packages live in.
2. **Build the import graph.** It reads every Python file, parses its `import` statements, and records which module imports which.
3. **Load the rules.** It runs `architecture.py`, which registers every function decorated with `@rule`.
4. **Check.** Each rule inspects the graph and reports a violation for every import that breaks it.
5. **Report.** Results are printed, or written as JSON or SARIF, and the command exits with `1` if any rule that isn't a warning failed.

## Your code is never imported

Archetype parses source files with Python's `ast` module. It doesn't import or run them. That means:

- It works without your project's dependencies installed.
- Import-time side effects, like connecting to a database, never happen.

The one file that does run is `architecture.py` itself, because rules are Python functions. Treat it like any other code in your repository. See [Security](security.md).

## The import graph

The graph has one node per module, named with its dotted name: `shop/api/routes.py` becomes `shop.api.routes`, and `shop/api/__init__.py` becomes `shop.api`. An edge from `a` to `b` means module `a` imports module `b`. Each edge remembers every import statement behind it, with its file, line and kind, which is how violations point at the exact lines to change.

Only imports between your own modules become edges. Imports of the standard library and third-party packages are recorded next to the graph, not in it: rules can name them as targets, as in `must_not_import("sqlalchemy")`, but cycle, layer and fan-in/fan-out checks never see them, so you never need to allow `os` or `requests`. See [third-party and standard library packages](rules.md#third-party-and-standard-library-packages).

Archetype resolves imports the way Python does:

| Statement in `shop/api/routes.py` | Edge to |
|---|---|
| `import shop.db.session` | `shop.db.session` |
| `from shop.db import session` | `shop.db.session` (a submodule) |
| `from shop.db import Session` | `shop.db` (a name defined in the package) |
| `from . import schemas` | `shop.api.schemas` |
| `from ..services import orders` | `shop.services.orders` |
| `from shop.db import *` | `shop.db` |

The graph records the imports as written: `import shop.db.session` is one edge to `shop.db.session`, and none to `shop.db`. Importing that submodule still runs `shop/db/__init__.py`, so the dependency checks, `must_not_depend_on()` and the `indirect=True` chains of `are_ordered()` and `independent()`, also follow the `__init__.py` of every package above an imported submodule. A module does not inherit its own package's initializer: what `shop/api/__init__.py` imports is not a dependency of `shop.api.routes`.

### Import kinds

Archetype records how each import runs:

| Kind | Example | Checked by rules |
|---|---|---|
| `runtime` | `import shop.db` at module level | Yes |
| `lazy` | `import shop.db` inside a function | Yes: it runs when the function is called |
| `type_checking` | `import shop.db` under `if TYPE_CHECKING:` | No: it never runs |

Leaving type-checking imports out means type hints don't cause layer violations or import cycles. To check them too, set [`include_type_checking_imports = true`](configuration.md#include_type_checking_imports). `archetype graph` always shows them: the Mermaid, DOT and HTML outputs draw type-checking-only edges dashed, and the JSON output gives each edge a `kind` and every import statement. In Python, `project.import_sites(source, target)` returns the statements behind one edge.

When a module imports the same target on several lines, rules that flag direct imports report each line, so one run shows every place to fix.

Violations from imports inside a function are marked in the terminal, since they are easy to miss in review:

```text
    - shop/services/orders.py:12
        imports flask (inside a function)
```

For a chain or a cycle, the location is that of its first import, and so is the mark: `(first import is inside a function)`. The [JSON report](reports.md#json-report-contract) gives every import violation an `import_kind`.

You can see the graph archetype built with `archetype graph .` (Mermaid, JSON, DOT or an offline HTML page), and a summary with `archetype doctor .`. See the [CLI reference](usage.md#diagnostics).

## Project layouts

Archetype finds your packages in the common layouts:

| Layout | Example | Modules are named from |
|---|---|---|
| Flat | `myapp/` at the project root | the project root |
| `src` | `src/myapp/` | `src/` |
| Namespace packages | packages without `__init__.py` | the project root or `src/` |
| Monorepo | several `*/src` folders | each `src/` folder |

Hidden folders (any name starting with a dot, such as `.venv`, `.github` or `.tox`) and `venv`, `env`, `__pycache__` and `node_modules` are always skipped. To leave out other paths, such as generated code or migrations, use [exclusions](configuration.md#exclude).

Run `archetype doctor .` to see the layout, package roots and module count archetype detected.

## Module patterns

Every check selects modules with a dotted pattern:

| Pattern | Matches |
|---|---|
| `myapp.api` | `myapp.api` and everything beneath it |
| `myapp.*` | Each direct child of `myapp`, without its submodules |
| `myapp.**.models` | A `models` module at any depth under `myapp` |
| `**` | Every module in the project |

`*` matches within one segment of a dotted name, and `**` matches any number of segments. Patterns use module names, not file paths: write `myapp.api`, not `src/myapp/api.py`.

If a pattern matches no modules, the rule is reported as a warning with suggestions instead of passing silently. A pattern that matches nothing is almost always a typo, or a name left behind after a rename.

## Rules

A rule is a Python function registered with `@rule("name")`. Inside it, you call one or more checks, such as `imports("myapp.api").must_not_import("myapp.db")`. A check that finds violations stops the rule and reports them all.

Each rule ends in one of these states:

| State | Meaning | Fails the run? |
|---|---|---|
| Passed | No violations. | No |
| Failed | At least one violation, or an error inside the rule. | Yes |
| Warned | Violations from a rule marked `@warn`, `@escalate` before its date, or `"warning"` in the config; or a pattern that matched nothing. | No |
| Skipped | Marked `@skip`, or turned `"off"` in the config. | No |

Rules can be organized into groups with `with group("name"):`. Groups organize the report, and `--group` runs one group on its own.

You can change a rule's severity in three places: with decorators in `architecture.py` (`@warn`, `@skip`, `@since`, `@escalate`), with per-rule policies in [configuration](configuration.md#rules), or with `policies` in [`archetype.run()`](python-api.md). See [Rule helpers](rules.md#rule-helpers).

## Violations

A violation has four parts:

- **module**: the module that broke the rule, such as `shop.api.routes`.
- **file** and **line**: where to fix it. Line `0` means the violation is about the whole file, for example a module that imports too many others.
- **message**: what went wrong, such as which module was imported.

Baselines, changed-files mode, CODEOWNERS routing, SARIF and GitHub annotations all work from these locations.

## Baselines

A baseline is a snapshot of the violations that exist today, so that only new ones fail. `archetype check . --write-baseline archetype-baseline.json` writes it, and `--baseline archetype-baseline.json` applies it. The file is plain JSON, one entry per violation:

```json
{
  "rule": "api-must-not-import-db",
  "group": null,
  "since_date": null,
  "module": "shop.api.routes",
  "target": "shop.db.session",
  "file": "shop/api/routes.py",
  "line": 1,
  "message": "Module 'shop.api.routes' must not import 'shop.db' (found import to 'shop.db.session')."
}
```

A direct import matches by rule (including group and `since_date`), source module and target module. The file, line and message are kept for reference. Moving an import to another line no longer makes it appear new.

For a cycle, dependency path or check without a single import target, `target` is null. Without a `fingerprint`, the source module, file and message identify the finding under that rule. Older snapshots without a `target` or `fingerprint` field still work: they fall back to this file-and-message match, also ignoring line numbers.

Some findings also have a `fingerprint`, and then the rule and fingerprint alone identify them:

- `no_cycles()` sets it to the sorted modules of each [group of modules that import each other](rules.md#import-cycles), so the group stays suppressed while the cycle shown for it, and its file and message, change. A module joining the group changes the fingerprint, and the group shows up as new.
- `must_not_depend_on()`, `layers(...).are_ordered(indirect=True)` and `independent(..., indirect=True)` set it to `"<source> → <target>"`, so a dependency chain stays suppressed when only the modules in the middle change, while a new source or target module still shows up as new.

- **Adding a second import of the same target** still counts as new. Each entry suppresses one violation, not every matching import.
- **Renaming a rule or a module** makes its entries stop matching.
- **Fixing a violation** leaves its entry unused. Unused entries cause no errors; regenerate the baseline from time to time so it shrinks with the code.

A rule passes when all its violations are suppressed. Rules that were skipped or that crashed are not affected by a baseline.

A baseline is for debt you mean to remove. For an import that is fine and should stay, add an [`Allow` exception](rules.md#allowing-specific-imports) to the rule instead: it sits next to the rule, needs a reason, and warns when it is no longer needed. To adopt archetype with a baseline step by step, see [Adopting archetype](adopting.md#2-freeze-what-exists-with-a-baseline).

## Caching

Building the graph is the slowest step, so archetype saves it in a `.archetype_cache/` folder at the project root and reuses it when no Python file has changed. To rebuild from scratch, pass `--no-cache`. To delete the saved graph, run `archetype cache clear`.

The folder ignores itself: it holds its own `.gitignore` (`*`) and a [`CACHEDIR.TAG`](https://bford.info/cachedir/), as pytest's and ruff's caches do, so you don't need to add it to your `.gitignore`. Archetype never edits your `.gitignore` or any other file of the project; `archetype check` writes only inside the cache folder, and to files you name in options such as `--write-baseline`. Versions before 0.8 kept the cache in a single `.archetype_cache` file and appended that name to `.gitignore`; that line is harmless, and you can delete it.

To keep the cache somewhere else, such as outside a read-only checkout, set the `ARCHETYPE_CACHE_DIR` environment variable:

```bash
ARCHETYPE_CACHE_DIR=~/.cache/archetype archetype check .
```

Each project gets its own folder inside it, such as `~/.cache/archetype/shop-1f0c9a7be254/`, so several projects can share one location. A relative path starts from the project folder. `archetype doctor` shows where the cache is.

`archetype cache clear` deletes only the cache of the project you run it on, in the location `ARCHETYPE_CACHE_DIR` gives at that moment. It deletes a folder only if archetype created it and it holds nothing but archetype's files. Otherwise it deletes nothing, says why and exits `1`.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | No rule failed. Warnings and skipped rules don't change this. |
| `1` | At least one rule failed, or archetype couldn't run. |

Archetype uses the same code `1` for both cases. To tell them apart in CI, look at the output: a failed rule is listed in the report, while a run that couldn't start prints a single `Error: ...` line to stderr and no report. See [exit codes](usage.md#exit-codes) for the full list.

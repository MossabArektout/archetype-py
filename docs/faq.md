---
seo_title: 'FAQ: ArchUnit for Python, import-linter and more | archetype'
description: >-
  Answers about archetype, the architecture testing tool for Python: how it compares to ArchUnit and import-linter, speed, monorepos and troubleshooting.
---

# FAQ and troubleshooting

## Frequently asked questions

### Does archetype import or run my code?

No. It reads source files and parses their `import` statements with Python's `ast` module. Your modules are never imported, so import-time side effects don't happen and your project's dependencies don't need to be installed.

The exception is `architecture.py`, which is ordinary Python that archetype runs to register your rules. See [Security](security.md).

While building the import graph, archetype ignores Python’s `SyntaxWarning` diagnostics, such as invalid escape sequences. Actual syntax errors still stop the analysis.

### Which imports does it check?

Imports between your own modules, and the standard library and third-party packages they import. Only your own modules are part of the import graph, so cycle and layer rules never need to mention `os` or `requests`. Rules can still name a package, such as "the domain must not import `sqlalchemy`": see [third-party and standard library packages](rules.md#third-party-and-standard-library-packages).

Imports inside functions are checked, because they run when the function is called. Imports under `if TYPE_CHECKING:` are not, because they never run; see [Import kinds](concepts.md#import-kinds) to change that. [How archetype works](concepts.md#the-import-graph) shows how each kind of import statement is resolved.

### Which Python versions are supported?

Archetype runs on Python 3.11 and newer. It's tested on Linux and Windows. It's pure Python and should work on macOS too, but macOS isn't part of the test matrix; please [report](https://github.com/MossabArektout/archetype-py/issues) any problem you hit there. It parses your code with the Python it runs on, so run it with a Python version at least as new as the syntax your code uses.

### Is there an ArchUnit for Python?

Yes, that's what archetype is for. [ArchUnit](https://www.archunit.org/) lets Java teams write architecture rules as unit tests. Archetype does the same for Python: rules like "the API layer must not import the database" are plain Python functions in `architecture.py`, and they run from the command line, in CI, and as tests in your [pytest suite](integrations.md#pytest).

The main difference is how the code is read. ArchUnit inspects compiled bytecode. Archetype parses your source files without importing or running them, and builds a static import graph. See [How archetype works](concepts.md).

### How is it different from a linter?

Linters look at one file at a time: style, likely bugs, unused imports. Archetype looks at how modules depend on each other across the whole project, which no single file can show. The two work well together.

### How is it different from import-linter?

Both check import contracts statically. The main differences:

- **Rules are Python.** Archetype rules are functions in `architecture.py`, so you can write [custom checks](custom-checks.md) against the import graph, and share rule sets as [installable packages](rules.md#shared-inheritable-rule-packs).
- **Adoption tools.** Archetype can [infer rules](rules.md#inferring-rules-from-your-code) from existing code, and has baselines, changed-files mode, `@since`, `@escalate` and trend reporting for [rolling rules out gradually](adopting.md).
- **Reporting.** Output is available as JSON and SARIF, as GitHub pull request annotations, and routed to CODEOWNERS. import-linter prints a text report.

import-linter has checks archetype doesn't: exhaustive layers, private modules, cycles between sibling packages, and third-party packages in layer and independence contracts.

`archetype migrate import-linter` translates your contracts into `architecture.py`. For what it writes, a contract-by-contract translation and an honest comparison, see [Coming from import-linter](migrating-from-import-linter.md).

### Does it work in a monorepo?

Yes. Archetype detects several `*/src` folders in one repository. You can also keep one `architecture.py` per project and check each with `archetype check path/to/project`. The pytest plugin checks each `architecture.py` against the project it belongs to. See [Set up a monorepo](monorepo.md).

### How fast is it?

The import graph is cached and reused until a Python file changes, which makes loading it 3 to 4 times faster on repeated runs. For numbers on larger projects, see [Performance](performance.md).

### Can I check rules from a test suite instead of the CLI?

Yes, in two ways. With archetype installed, `pytest` collects `architecture.py` and runs each rule as a test ([pytest](integrations.md#pytest)). Or call [`archetype.run()`](python-api.md) from any Python code and inspect the returned report.

### Does archetype send any data anywhere?

Not by default. `archetype check` and the other core commands make no network calls and send no telemetry. Only the opt-in `archetype ai` commands contact the endpoint you configure, and only when you run them ([AI setup and interview](usage.md#ai-setup-and-interview-opt-in)). `archetype ai interview --ai-draft` sends your policy text plus `architecture.py` and `ARCHITECTURE.md` to that endpoint, and `archetype ai setup --verify` makes a small request to check the configuration.

## Troubleshooting

### `Error: architecture.py not found`

Archetype looks for `architecture.py` in the path you pass to `archetype check`. Run `archetype init .` in your project root to create one, or pass the correct path: `archetype check path/to/project`.

### `Error: failed to import architecture.py`

`architecture.py` raised an exception while archetype loaded it, so no rule ran. The message gives the line of `architecture.py` the error came from, then the exception's type and message, such as `(line 2): ModuleNotFoundError: No module named 'acme_rules'`. Common causes:

- An import in `architecture.py` that isn't installed in the environment archetype runs in, such as a [shared rule pack](rules.md#shared-inheritable-rule-packs). Install it, or run archetype from the project's environment.
- A syntax error or typo. Run `python architecture.py` to see the full traceback.

### A rule reports `Rule error: ...`

The rule function raised an exception instead of finishing its checks. Archetype counts it as a failed rule and keeps running the others. Only the exception's message is shown, so to see the traceback, run that one rule from Python and print its error:

```bash
python -c "import archetype, architecture, traceback; r = archetype.run('.', rules=architecture.my_rule); traceback.print_exception(r.results[0].error)"
```

Replace `my_rule` with the function's name.

### A rule always passes

- Check that the function has the `@rule("...")` decorator, and that `@rule` is the top decorator. Functions without it aren't registered.
- Check the report for a warning like `Source pattern 'myapp.controllers' matched 0 modules`. A pattern that matches nothing usually has a typo, or uses a name from before a rename.

### `Error: N imports of the project's own modules did not resolve`

The code imports its modules from a different folder than the one archetype analyzes. Running `archetype check .` at a repository root whose code lives in `backend/app`, while the code says `from app.models import User`, is the usual case: archetype names the module `backend.app.models`, the import `app.models` resolves to nothing, and no rule would ever see it. Rather than report every rule as passing, archetype stops and names the folder the code imports from:

```text
Error: 83 imports of the project's own modules did not resolve, so no rule checks them (archetype resolved 0 other internal imports).
  backend/app/api/deps.py:11 imports app.core, which archetype calls backend.app.core
  ...
The code imports its modules from backend/, but archetype is analyzing . as the import root.
Fix: run archetype on that folder (archetype check backend), with architecture.py and any archetype.toml inside it.
```

Move `architecture.py` into that folder and run archetype there, as in a [monorepo](monorepo.md). It is an error when at least as many of the project's own imports fail to resolve as resolve; below that (a vendored copy of a library that imports itself by its own name, for example) it is a warning, which fails the run under `--strict`. If those files are not part of your project, leave them out with [`exclude`](configuration.md#exclude). `archetype doctor .` shows the count as `Unresolved own imports`. The same check guards the other ways to run rules: pytest reports it as a collection error for `architecture.py`, and `archetype.run()` raises `IncompleteAnalysisError` (a `ValueError`).

An import only counts when the module it names exists in the project under a longer name, inside a plain folder (no `__init__.py`). A subpackage named like a library, such as `myapp/graphql/` next to `import graphql.error`, is not mistaken for one, and neither is a standard library name.

### `Warning: N module names are used in more than one folder`

Two projects in the repository have a module with the same name, such as `common.x` in both `services/a/src` and `services/b/src`. Archetype treats them as one module and combines their imports, so it can report a cycle or another violation that is in neither project:

```text
Warning: 2 module names are used in more than one folder. Archetype treats files with the same module name as one module and combines their imports, so it can report cycles and other violations that are in none of them.
  common.x: services/a/src/common/x.py, services/b/src/common/x.py
  common.y: services/a/src/common/y.py, services/b/src/common/y.py
Fix: check each project separately (archetype check services/a), with its own architecture.py. See https://archetype-py.com/monorepo/
```

Give each project its own `architecture.py`, as in a [monorepo](monorepo.md), or leave one copy out with [`exclude`](configuration.md#exclude). The warning fails the run under `--strict`. A package split across folders on purpose, where only `__init__.py` is repeated, doesn't cause it, unless the `__init__.py` files in several folders import the project's own modules.

### A pattern matches no modules

Patterns use dotted module names, not file paths: `myapp.api`, not `src/myapp/api.py`. Run `archetype doctor .` to see the package roots and modules archetype found, or `archetype graph . --format json` for the full list.

### Imports are missing from the graph

- Only your own modules are nodes. Third-party and standard library imports are kept out of the graph on purpose; `project.external_imports_of(module)` lists them.
- The modules must live under a detected package root. `archetype doctor .` shows the roots archetype is using.
- Check that the file isn't left out by an [`exclude`](configuration.md#exclude) pattern.

### `@since(...)` behaves unexpectedly

Use the `YYYY-MM-DD` format. `@since` reads Git history, so the project must be in a Git repository with its history available. In CI, check out the full history; with `actions/checkout`, set `fetch-depth: 0`.

### Results look outdated

The import graph cache is rebuilt when a Python file changes. If something still looks stale, run with `--no-cache` to rebuild from scratch, or delete the cache with `archetype cache clear`.

### The pre-commit hook says the CLI isn't on `PATH`

The built-in hook runs the `archetype` command. If you installed archetype in a virtual environment, activate it before committing, or use the [pre-commit framework](integrations.md#using-the-pre-commit-framework), which manages its own environment.

## Still stuck?

[Open an issue](https://github.com/MossabArektout/archetype-py/issues) with the command you ran, the output, and the output of `archetype doctor .`. Questions are welcome.

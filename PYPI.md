<!-- PYPI.md is generated from README.md by scripts/generate_pypi_md.py. -->
<!-- Do not edit it directly: edit README.md, then run the script. -->
<!-- CI (ci.yml, packaging job) fails if this file is out of date. -->

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/MossabArektout/archetype-py/main/assets/logo-dark.svg">
    <img src="https://raw.githubusercontent.com/MossabArektout/archetype-py/main/assets/logo-light.svg" alt="archetype-py" width="360">
  </picture>
</h1>

archetype-py is an architecture testing tool that helps Python teams stop unwanted dependencies between modules before they merge. You write rules like "the API layer must not import the database" as plain Python functions, and CI fails with the exact file and line when someone breaks one.

<p align="center">
  <img src="https://raw.githubusercontent.com/MossabArektout/archetype-py/main/assets/demo-map.gif" alt="Diagram of the packages in Dify's backend and the imports between them. Searching for the module libs.workspace_permission shows that 3 modules import it, then Show impact lists the 1,455 modules a change to it can affect, and why" width="800">
</p>

<p align="center"><em>Dify's backend, 3,300 modules. Only 3 import this file directly, but a change to it can affect 1,455.<br>Make this map of your own project with <code>archetype graph . --format html &gt; graph.html</code></em></p>

**Documentation: [archetype-py.com](https://archetype-py.com/)**

## What is this project?

### Problem

Python teams usually agree on a structure: which layer may call which, which packages stay independent, which modules are private. Keeping to it is hard:

- **It breaks one import at a time.** The API reaches into the database, one feature package starts depending on another, a circular import appears. Each change looks reasonable in its own pull request.
- **The usual checks don't look at it.** Linters check style, type checkers check types, and tests check behavior.
- **Code review doesn't scale.** The rules live in team memory, and AI tools now write code faster than anyone can review its structure.
- **Existing codebases already break the rules.** A check that fails on hundreds of old violations gets turned off.

This affects teams whose Python project has grown past a few modules. A small script with no real module boundaries doesn't need it.

[import-linter](https://github.com/import-linter/import-linter) and [Tach](https://github.com/tach-org/tach) also check imports, with rules written in configuration files. Archetype's rules are Python functions, and it adds baselines, dated rules, SARIF output and pull request annotations. Those tools have checks Archetype lacks; see the detailed comparisons with [import-linter](https://github.com/MossabArektout/archetype-py/blob/main/docs/migrating-from-import-linter.md) and [Tach](https://github.com/MossabArektout/archetype-py/blob/main/docs/migrating-from-tach.md).

### Demo

Two rules fail here. Each one names the file and line of the forbidden import, and the command exits `1`:

<p align="center">
  <img src="https://raw.githubusercontent.com/MossabArektout/archetype-py/main/assets/demo-check.svg" alt="Terminal output of archetype check: two rules fail, each pointing at the file and line of the forbidden import, and the command exits 1" width="720">
</p>

## Found with archetype

- [zigpy #2101](https://github.com/zigpy/zigpy/pull/2101): a circular import that crashed `zigpy.zgp.manager` when it was imported first (merged)
- [Dify](https://dev.to/mossab_arektout/difys-docs-say-never-depend-on-the-web-framework-i-found-15-flask-imports-466n): 15 Flask imports in `services/`, which its docs say should never depend on the web framework (article)

## Does it work well?

### Evaluation

The benchmark measures how long a full check takes. It runs cycle, layer and forbidden-import rules on generated projects with `api`, `services` and `db` layers, with the cache bypassed.

The baseline spent most of its time building the import graph. Version 0.8.0 rewrote that step, and a check of 1,004 files went from 2.91 s to 0.76 s:

| Files | Imports | Total before 0.8.0 | Total in 0.8.0 |
|---:|---:|---:|---:|
| 154 | 735 | 0.25 s | 0.09 s |
| 504 | 3,964 | 1.17 s | 0.27 s |
| 1,004 | 9,945 | 2.91 s | 0.76 s |
| 10,004 | 99,945 | not measured | 8.50 s |

The earlier numbers were measured with Python 3.14 and the later ones with Python 3.11, both on Windows, so treat the difference as approximate. The projects are synthetic, and real code may behave differently. Later runs on unchanged code are faster because the graph is cached.

To rerun it from a clone (this overwrites `BENCHMARKS.md`):

```bash
python benchmarks/run_benchmarks.py
```

Full results are in [`BENCHMARKS.md`](https://github.com/MossabArektout/archetype-py/blob/main/BENCHMARKS.md), and the code is in [`benchmarks/`](https://github.com/MossabArektout/archetype-py/tree/main/benchmarks).

### Testing

More than 1,000 automated tests cover the import graph, every built-in rule, the command line, the pytest plugin and the example projects. They need no database, API key or container. From a clone:

```bash
pip install -e ".[dev]"
pytest
```

Performance regression tests are separate: `pytest -m benchmark`.

### Monitoring

Archetype is a command-line tool, so there is no running service to monitor, and it sends no telemetry. What you can monitor is your own project's violations over time. Each run adds a line to a local file:

```bash
archetype check . --record-trend archetype-trend.jsonl
archetype trend archetype-trend.jsonl
```

The report lists the violations and the passed, failed and warned rules for each run. The violation count matters most: if it rises, new code is breaking the rules. See [Trend reporting](https://github.com/MossabArektout/archetype-py/blob/main/docs/usage.md#trend-reporting).

## Can I run and reproduce it?

### Quickstart

You need Python 3.11 or newer, pip and Git. Clone the repository, install the package, and check the small example shop:

```bash
git clone https://github.com/MossabArektout/archetype-py.git
cd archetype-py
pip install .
cd examples/shop
archetype check .
```

All three rules pass. To see a failure, add `from shop.db import session` to the top of `shop/api/routes.py` and run the check again:

```text
  ✗ api-must-not-import-db
    - shop/api/routes.py:1
        imports shop.db.session
```

#### Use it in your own project

You don't need the clone for this. Install from PyPI:

```bash
pip install archetype-py
```

Create `architecture.py` at your project root, replacing `myapp` with your package, then run `archetype check .`:

```python
from archetype import imports, rule

@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("myapp.api").must_not_import("myapp.db")
```

You can also start from generated rules:

- `archetype init . --infer` writes rules from [the structure your code already has](https://github.com/MossabArektout/archetype-py/blob/main/docs/rules.md#inferring-rules-from-your-code).
- `archetype add --list` shows [templates](https://github.com/MossabArektout/archetype-py/blob/main/docs/templates.md) for Django, FastAPI, Flask, Celery and common architecture styles.
- [Presets](https://github.com/MossabArektout/archetype-py/blob/main/docs/presets.md) enforce a whole style in one line of `architecture.py`.
- `archetype ai interview` turns written policy into rules, using your own model endpoint. It is off by default and installed with `pip install "archetype-py[ai]"`. `--ai-draft` sends your policy text and architecture files to the endpoint you configure; see [AI setup and interview](https://github.com/MossabArektout/archetype-py/blob/main/docs/usage.md#ai-setup-and-interview-opt-in).

If your code already breaks some rules, record today's violations once and fail only on new ones:

```bash
archetype check . --write-baseline archetype-baseline.json
archetype check . --baseline archetype-baseline.json
```

[Adopting archetype](https://github.com/MossabArektout/archetype-py/blob/main/docs/adopting.md) covers this and other gradual options.

#### Rules you can write

| Rule | Example |
|---|---|
| Forbidden imports | `imports("myapp.api").must_not_import("myapp.db")` |
| Forbidden indirect dependencies | `imports("myapp.api").must_not_depend_on("myapp.db")` |
| Allowlisted imports | `imports("myapp.domain").must_only_import_from("myapp.domain", "myapp.core")` |
| Layer order | `layers(["myapp.api", "myapp.services", "myapp.db"]).are_ordered()` |
| Strict layering (no skipping layers) | `layers([...]).are_adjacent()` |
| Independent feature packages | `independent(["myapp.billing", "myapp.orders", "myapp.shipping"])` |
| No import cycles | `no_cycles("myapp")` |
| Private internals | `module("myapp.core.internal").only_imported_within("myapp.core")` |
| Public API from `__all__` | `public_api("myapp.billing").enforce()` |
| Deprecated modules with a sunset date | `deprecated("myapp.legacy", sunset="2027-06-30")` |
| Import depth and coupling limits | `imports("myapp.api.*").fan_out_at_most(8)` |
| Naming conventions | `classes_in("myapp.services").all_match(r"[A-Z]\w*Service")` |

`imports` comes from `archetype`; the rest come from `archetype.rules`. Every check, the pattern syntax, and worked examples are in **[Writing rules](https://github.com/MossabArektout/archetype-py/blob/main/docs/rules.md)**.

#### Local development

To work on Archetype itself, from the root of the clone:

```bash
python -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
ruff check archetype tests
mypy --strict archetype/api.py archetype/project.py
archetype check .
```

[`CONTRIBUTING.md`](https://github.com/MossabArektout/archetype-py/blob/main/CONTRIBUTING.md) explains the workflow for pull requests.

#### Troubleshooting

- **`architecture.py not found`:** pass the folder that contains it, or create one with `archetype init .`.
- **A pattern matches no modules:** patterns are module names (`myapp.api`), not paths (`src/myapp/api.py`). `archetype doctor .` shows what Archetype found.
- **Imports did not resolve:** run Archetype on the folder your code imports from, for example `archetype check backend`.

The [FAQ](https://github.com/MossabArektout/archetype-py/blob/main/docs/faq.md#troubleshooting) covers the other errors.

### Data and configuration

Archetype needs two inputs, both already in your project:

| Input | Required | What it is |
|---|---|---|
| Your Python files | Yes | Parsed, never imported, so your project's dependencies don't need to be installed |
| `architecture.py` | Yes | Your rules, at the root of the folder you check |
| `archetype.toml`, or `[tool.archetype]` in `pyproject.toml` | No | Default settings |

There are no datasets to download, and no environment variables, accounts or API keys to set. Only the optional, opt-in `archetype ai` commands make network requests; `archetype check` never does. An example `archetype.toml`, where every setting is optional:

```toml
packages = ["myapp"]                   # default: auto-detected
exclude = ["/vendor/", "migrations"]   # paths to leave out

[rules]
"legacy-boundary" = "warning"          # or "error", "off"
```

See [Configuration](https://github.com/MossabArektout/archetype-py/blob/main/docs/configuration.md) for every setting.

### Deployment

Archetype is a package, so there is no hosted app. Releases are published on [PyPI](https://pypi.org/project/archetype-py/), and the documentation site is hosted on GitHub Pages. Both are deployed by GitHub Actions, as described under [CI/CD](#cicd).

To run it on your own pull requests, add one step to a GitHub Actions job. It needs no secrets, includes checkout and Python setup, and shows violations as inline annotations:

```yaml
- uses: MossabArektout/archetype-py@v0.8.1
```

Or use pre-commit:

```yaml
repos:
  - repo: https://github.com/MossabArektout/archetype-py
    rev: v0.8.1
    hooks:
      - id: archetype
```

With Archetype installed, `pytest` also runs each rule in `architecture.py` as a test. [CI and integrations](https://github.com/MossabArektout/archetype-py/blob/main/docs/integrations.md) covers GitLab CI, Azure Pipelines and more.

`archetype check` executes `architecture.py`. Don't run it on untrusted changes, such as a fork's pull request, in a job that has secrets or write access. See [`SECURITY.md`](https://github.com/MossabArektout/archetype-py/blob/main/SECURITY.md).

## How was it built?

### Architecture

```text
Python files ────► import graph ──┐
                                  ├──► run each rule ──► report + exit code
architecture.py ─► rules ─────────┘
```

1. Archetype finds your packages in flat, `src`, namespace-package and monorepo layouts.
2. It parses each file with Python's `ast` module and builds a graph of which module imports which.
3. It runs `architecture.py`, which registers each `@rule` function.
4. Each rule inspects the graph and reports the imports that break it.
5. The results are printed, or written as JSON or SARIF. The exit code is `1` if a rule failed.

The graph is separate from the rules so that files are parsed once, however many rules you have. It also keeps the line of every import, which is how a violation can point at the code to change. [How archetype works](https://github.com/MossabArektout/archetype-py/blob/main/docs/concepts.md) has the details.

### Project structure

```text
archetype/
    analysis/     parsing, import graph, cache, module patterns
    dsl/          the imports(...) query API
    rules/        built-in checks: layers, cycles, boundaries, naming...
    templates/    rule sets installed by `archetype add`
    plugin/       pytest plugin
    infer.py      generates rules from existing code
    check.py      command line interface
architecture.py   Archetype's rules for its own code
benchmarks/       performance benchmarks
docs/             documentation pages
examples/         sample projects: Django, FastAPI, shop, shared rules
tests/            test suite
```

### Decisions and trade-offs

- **Parsing over importing.** I chose to parse source files over importing them because a check should run without the project's dependencies or import-time side effects. The downside is that imports built at runtime are invisible. I accepted it because most imports are ordinary `import` statements.
- **Python rules over a configuration file.** I chose Python functions over TOML because teams need custom checks and rule sets they can share as packages. The downside is that `architecture.py` gets executed. I accepted it because it lives in your repository and is reviewed like the rest of your code.
- **A graph of your own modules only.** I chose to keep third-party packages out of the graph because layer and cycle rules would otherwise have to allow `os` or `requests`. The downside is that layer and independence rules can't include a package. I accepted it because rules can still forbid one by name.

### CI/CD

On every pull request and every push to `main`, GitHub Actions runs:

- **[Tests, lint and types](https://github.com/MossabArektout/archetype-py/blob/main/.github/workflows/ci.yml):** the test suite on Linux and Windows with Python 3.11 to 3.14, and once with the oldest supported dependencies. It also runs `ruff`, `mypy --strict` on the public API, and Archetype on its own code.
- **[Dependency audit](https://github.com/MossabArektout/archetype-py/blob/main/.github/workflows/pip-audit.yml):** `pip-audit`, which also runs weekly.
- **[Action self-test](https://github.com/MossabArektout/archetype-py/blob/main/.github/workflows/action-self-test.yml):** the GitHub Action, run the way a user would run it.

If a check fails, the pull request shows it as failed. Pushing a version tag starts the [release workflow](https://github.com/MossabArektout/archetype-py/blob/main/.github/workflows/publish.yml): it runs the tests, and builds and publishes to PyPI only if they pass. Documentation changes on `main` are [deployed to the site](https://github.com/MossabArektout/archetype-py/blob/main/.github/workflows/docs.yml) automatically.

## Scope

### Limitations

- **Dynamic imports are not detected.** A module loaded with `importlib.import_module("myapp.db")` won't break a rule against importing `myapp.db`.
- **Only imports are checked.** If one layer reaches another through dependency injection or events, no rule sees it.
- **Some import-linter checks are missing.** There is no equivalent for exhaustive layers, private modules, or cycles between sibling packages, so a team that relies on them can't switch completely.
- **macOS is not tested in CI.** Archetype is pure Python and should work there, but a macOS-only bug could go unnoticed.
- **The benchmarks use generated projects.** They show how time grows with size, not how long your codebase will take.
- **It is still in beta.** Read the [changelog](https://github.com/MossabArektout/archetype-py/blob/main/CHANGELOG.md) before upgrading.

### Future work

In order of priority:

1. **Add checks for exhaustive layers and cycles between sibling packages**, so teams can move from import-linter without losing coverage.
2. **Warn about `importlib.import_module` calls with a fixed module name**, because they can currently bypass a rule unnoticed.
3. **Add macOS to the CI test matrix**, to replace "should work" with evidence.
4. **Benchmark real open-source projects**, because generated code may not reflect how real projects import modules.

To suggest something else or report a bug, [open an issue](https://github.com/MossabArektout/archetype-py/issues). Contributions are welcome: see [`CONTRIBUTING.md`](https://github.com/MossabArektout/archetype-py/blob/main/CONTRIBUTING.md).

## Thank you

Thank you to [everyone who has contributed](https://github.com/MossabArektout/archetype-py/graphs/contributors) code, bug reports and ideas. Many of the fixes since the last release came from you.

If archetype is useful to you, please [star it on GitHub](https://github.com/MossabArektout/archetype-py): it helps other Python developers find it.

## License

MIT. See [`LICENSE`](https://github.com/MossabArektout/archetype-py/blob/main/LICENSE).

<!-- PYPI.md is generated from README.md by scripts/generate_pypi_md.py. -->
<!-- Do not edit it directly: edit README.md, then run the script. -->
<!-- CI (ci.yml, packaging job) fails if this file is out of date. -->

# archetype-py

**Architecture tests for Python.** Write rules like "the API layer must not import the database" in plain Python, and fail CI the moment someone breaks one.

<p align="center">
  <img src="https://raw.githubusercontent.com/MossabArektout/archetype-py/main/assets/demo-check.svg" alt="Terminal output of archetype check: two rules fail, each pointing at the file and line of the forbidden import, and the command exits 1" width="720">
</p>

Archetype builds a static import graph of your project (your code is never imported or run), checks it against the rules in `architecture.py`, and points at the exact file and line of every violation.

**Documentation: [archetype-py.com](https://archetype-py.com/)**

## Why

Linters check style, type checkers check types, and tests check behavior. Nothing checks *structure*, so it erodes one reasonable-looking import at a time: the API reaches into the database, one feature package quietly starts depending on another, a circular import appears. The rules that would have prevented it live in team memory and code review comments. That doesn't scale, especially now that AI tools write code faster than anyone can review its shape.

Archetype turns those rules into checks that run in CI, in a pre-commit hook, and in pytest.

## When to Use / When Not to Use

Use archetype-py when:

- You want architecture rules to run automatically in CI and pytest.
- You need to prevent forbidden imports, layer violations, or import cycles.
- You are adopting architecture checks incrementally in a legacy codebase (baseline mode).

Do not use archetype-py when:

- You only need style/type checks (linters and type checkers are enough).
- Your project is a very small script with no meaningful module boundaries.
- You are looking for runtime policy enforcement instead of static import-graph checks.

## Quick Start

Install the package (requires Python 3.11+):

```bash
pip install archetype-py
```

Rules live in an `architecture.py` file at your project root. A rule is a plain Python function:

```python
# architecture.py
from archetype import imports, rule

@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("myapp.api").must_not_import("myapp.db")
```

Run it:

```bash
archetype check .
```

When someone breaks the rule, the check names the exact file and line and exits `1`:

```text
General
=======
  ✗ api-must-not-import-db
    - myapp/api/routes.py:1
        imports myapp.db.session
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

Don't want to write rules by hand? Generate them from the structure your code already has:

```bash
archetype init . --infer
```

```text
Analyzed shop: 25 modules, 22 internal imports, 8 top-level components.

  Layers          api → services → repositories → db → core
  Independent     billing, orders, shipping
  Protected       core.internal (already leaking)
  Cycles          found in 2 places (added as a warning)
  Possible leaks  db → api (1×)

Wrote ./architecture.py: 5 rules, no failures today, 3 warnings pointing at problems that already exist.
```

The inferred rules pass on today's code, so the first run is green and every later run catches new drift. Problems that already exist are added as warnings, with the evidence in comments, so nothing is hidden. See [how inference works](https://github.com/MossabArektout/archetype-py/blob/main/docs/rules.md#inferring-rules-from-your-code).

Or start from a curated rule set for your framework or architecture style:

```bash
archetype add --list                  # django, fastapi, flask, celery, layered, hexagonal, clean
archetype add django-best-practices   # thin views, services and selectors, private app internals
```

See [rule templates](https://github.com/MossabArektout/archetype-py/blob/main/docs/templates.md). Or enforce a whole style with one line of `architecture.py`:

```python
from archetype import use
from archetype.presets import layered

use(layered(["api", "services", "repositories", "db"], root="myapp"))
```

`hexagonal()` and `django_apps()` work the same way. See [architecture presets](https://github.com/MossabArektout/archetype-py/blob/main/docs/presets.md).

## What You Can Check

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

## How It Compares

| | archetype-py | [import-linter](https://github.com/import-linter/import-linter) 2.18 | [Tach](https://github.com/tach-org/tach) 0.35 |
|---|---|---|---|
| Rules are written in | Python functions | INI / TOML contracts | TOML |
| Forbidden imports, layers, independent packages | ✅ | ✅ | ✅ |
| Custom checks | ✅ Plain functions next to the rules | Custom contract types | — |
| Naming conventions, deprecated modules with a sunset date | ✅ | — | Deprecated dependencies, without a date |
| Generate rules from your current code | ✅ `init --infer` | — | ✅ `tach sync` |
| Gradual adoption: baselines, changed-files mode, `@since` / `@escalate` | ✅ | Per-contract ignore list | Inline `tach-ignore` comments |
| SARIF output and inline PR annotations | ✅ | — | — |
| Checks third-party packages | ✅ Forbidden and allowed imports | ✅ Also in layers and independence | ✅ Also against declared dependencies (`check-external`) |
| Exhaustive layers, private modules, cycles between sibling packages | — | ✅ | ◐ Cycles between the modules declared in `tach.toml` |

Each comparison was checked by running the tools on the same projects; the full tables, with what each tool supports partly or not at all, are in [Coming from import-linter](https://github.com/MossabArektout/archetype-py/blob/main/docs/migrating-from-import-linter.md) and [Coming from Tach](https://github.com/MossabArektout/archetype-py/blob/main/docs/migrating-from-tach.md). `archetype migrate import-linter` turns import-linter contracts into `architecture.py`, and the tools can run side by side while you switch over.

## A Fuller Example

Rules can be grouped, made warning-only, or scoped to new code:

```python
from archetype import group, imports, rule, since, warn
from archetype.rules import no_cycles

with group("Layer boundaries"):
    @rule("api-must-not-import-db")
    def api_must_not_import_db() -> None:
        imports("myapp.api").must_not_import("myapp.db")

@rule("services-should-not-use-db-internals")
@warn  # reported, but never fails the run
def services_should_not_use_db_internals() -> None:
    imports("myapp.services").must_not_import("myapp.db.internal")

@rule("recent-code-must-not-use-legacy")
@since("2026-01-01")  # only checks files changed after this date
def recent_code_must_not_use_legacy() -> None:
    imports("myapp.api").must_not_import("myapp.legacy")

@rule("no-import-cycles")
def no_import_cycles() -> None:
    no_cycles("myapp")
```

```text
General
=======
  ⚠ services-should-not-use-db-internals
    - myapp/services/reports.py:1
        imports myapp.db.internal.session
  ✓ recent-code-must-not-use-legacy (since 2026-01-01)
  ✓ no-import-cycles
  2 passed, 0 failed

Layer boundaries
================
  ✗ api-must-not-import-db
    - myapp/api/users.py:7
        imports myapp.db.internal.session
  0 passed, 1 failed
Summary: 2 passed, 1 failed, 1 warned, 0 skipped, 4 total rules.
```

If a rule's pattern matches no modules (usually a typo, or a rename the rule missed), it is reported as a warning with suggestions instead of passing silently.

For copy-paste rules covering the most common checks (API must not import the database, services must not import the API, no import cycles, and protected internal modules), see [Rule recipes](https://github.com/MossabArektout/archetype-py/blob/main/docs/recipes.md).

For a complete rule file for a layered FastAPI project, see [`examples/fastapi/`](https://github.com/MossabArektout/archetype-py/tree/main/examples/fastapi). For a runnable Django project with layered apps, a pure-Python domain and enforced app boundaries, see [`examples/django/`](https://github.com/MossabArektout/archetype-py/tree/main/examples/django).

## Adopting It in an Existing Codebase

You don't have to fix everything before turning it on:

- **Start from what you have.** `archetype init . --infer` writes rules that already pass, and marks existing problems as warnings.
- **Freeze old violations.** `archetype check . --write-baseline archetype-baseline.json` records today's violations; `--baseline archetype-baseline.json` then fails only on new ones.
- **Check only what a PR touches.** `archetype check . --changed-from origin/main`.
- **Tighten gradually.** `@since("2026-01-01")` applies a rule to recently changed files only, and `@escalate(warn_until="2027-06-30")` turns a warning into a failure on a set date.
- **Show progress.** `--record-trend archetype-trend.jsonl` tracks the violation count over time, and `archetype trend` charts it.

Details in [Adopting archetype](https://github.com/MossabArektout/archetype-py/blob/main/docs/adopting.md).

## Optional AI Setup and Interview (Opt-In)

AI is **off by default** and only runs when you explicitly invoke an `archetype ai` command. It needs the optional extra:

```bash
pip install "archetype-py[ai]"
```

Configure your own OpenAI-compatible endpoint and model in a user-level file (`ARCHETYPE_AI_CONFIG` overrides its path):

```bash
archetype ai setup          # writes %APPDATA%\archetype\ai.toml on Windows, ~/.config/archetype/ai.toml elsewhere
archetype ai setup --show   # resolved configuration, key masked
archetype ai setup --reset  # disable AI
```

No API key is stored. Export it in the environment variable named by `api_key_env` (`ARCHETYPE_AI_API_KEY` by default); `archetype ai setup` prints both the bash (`export`) and PowerShell (`$env:`) forms. Project files cannot configure AI: `archetype.toml` and `pyproject.toml` are ignored, so a hostile repository cannot redirect requests or receive your key.

The questionnaire and `--answers` use no model and send nothing; only `--ai-draft` contacts the configured endpoint:

```bash
archetype ai interview .                      # guided questions
archetype ai interview . --template > answers.toml  # print a fillable answers.toml
archetype ai interview . --answers answers.toml --dry-run
archetype ai interview . --answers answers.toml --append
archetype ai interview . --ai-draft "the api layer must never import the db layer"
```

`--ai-draft` sends the policy text plus the contents of `architecture.py` and `ARCHITECTURE.md` (if present) to the configured endpoint.

Generated rules use only the public API and are executed against the project's real import graph before anything is written. Rules that raise errors are refused. Rules that name missing modules or already fail are flagged: writing them needs confirmation, or `--allow-flagged` when answers come from a file or there is no terminal. `--ai-draft` turns one plain-English policy into a single rule and rejects unsafe drafts before they run. A questionnaire rule that names a missing module is flagged (writable with confirmation or `--allow-flagged`), while an AI-drafted rule that names a missing module is rejected, not flagged.

## Run It Everywhere

**GitHub Actions**, in one step (checkout and Python setup included):

```yaml
- uses: MossabArektout/archetype-py@v0.8.0
```

Violations show up as inline annotations on the pull request. If a `CODEOWNERS` file exists, each violation is tagged with the team that owns the file.

**pre-commit**:

```yaml
repos:
  - repo: https://github.com/MossabArektout/archetype-py
    rev: v0.8.0
    hooks:
      - id: archetype
```

**pytest**: with Archetype installed, `pytest` picks up `architecture.py` and runs each rule as a test.

**Anywhere else**, run `archetype check .`. It exits `1` on failures, and `--format json` or `--format sarif` gives machine-readable output.

GitLab CI, Azure Pipelines, the built-in hook installer, and shell completion are covered in [CI and integrations](https://github.com/MossabArektout/archetype-py/blob/main/docs/integrations.md).

## Documentation

The full documentation, with a tutorial, guides, architecture patterns and an API reference, is at **[archetype-py.com](https://archetype-py.com/)**. Its pages also live in [`docs/`](https://github.com/MossabArektout/archetype-py/tree/main/docs):

- **[Tutorial](https://archetype-py.com/tutorial/)**: build a complete rule set on a sample project, from the first rule to CI
- **[Architecture Patterns](https://archetype-py.com/patterns/)**: ready-made rules for layered, hexagonal, clean, modular monolith and Django projects
- **[Writing rules](https://github.com/MossabArektout/archetype-py/blob/main/docs/rules.md)**: every check, module patterns, decorators, inference, severity escalation, and shared rule packs
- **[Rule recipes](https://github.com/MossabArektout/archetype-py/blob/main/docs/recipes.md)**: copy-paste rules for layer boundaries, import cycles, and protected internal modules
- **[CLI reference](https://github.com/MossabArektout/archetype-py/blob/main/docs/usage.md)**: every command and flag, example output, diagnostics, trends, and exit codes
- **[CI and integrations](https://github.com/MossabArektout/archetype-py/blob/main/docs/integrations.md)**: GitHub Actions, GitLab CI, Azure Pipelines, pre-commit, pytest, CODEOWNERS, and shell completion
- **[Report formats](https://github.com/MossabArektout/archetype-py/blob/main/docs/reports.md)**: the JSON report contract, SARIF, and import graph export
- **[Python API](https://github.com/MossabArektout/archetype-py/blob/main/docs/python-api.md)**: run checks from Python with `archetype.run()`, and write your own checks against the import graph
- **[Changelog](https://github.com/MossabArektout/archetype-py/blob/main/CHANGELOG.md)**

## Security

Archetype's core `check` pipeline makes no network calls and sends no telemetry. The optional `archetype ai` commands are the only code that performs network I/O, and only when you explicitly run them. `--ai-draft` sends the policy text plus the contents of `architecture.py` and `ARCHITECTURE.md` (if present) to the endpoint the user configured. AI is disabled by default, the key is read only from the environment variable you name, nothing is stored in the repository, and no key is ever printed. Note that `architecture.py` is ordinary Python and is executed when you run `archetype check`, so don't run it on untrusted changes (for example, from a fork's pull request) in a CI job that has secrets or write access. See [`SECURITY.md`](https://github.com/MossabArektout/archetype-py/blob/main/SECURITY.md).

## Contributing

Contributions of every size are welcome: bug reports, rule ideas, docs, integrations, and performance work. Feedback counts too. If something here is confusing or missing, [open an issue](https://github.com/MossabArektout/archetype-py/issues).

New to open source? Start with an issue labeled
[`good first issue`](https://github.com/MossabArektout/archetype-py/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22).
Questions are welcome on any issue.

See [`CONTRIBUTING.md`](https://github.com/MossabArektout/archetype-py/blob/main/CONTRIBUTING.md) for the development setup.

If archetype caught a bad import before it merged, a ⭐ on [GitHub](https://github.com/MossabArektout/archetype-py) helps other teams find it.

## License

MIT. See [`LICENSE`](https://github.com/MossabArektout/archetype-py/blob/main/LICENSE).

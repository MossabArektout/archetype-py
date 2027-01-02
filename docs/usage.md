---
seo_title: 'archetype CLI Reference: Commands, Flags and Exit Codes'
description: >-
  Every archetype command and flag: check, init, graph, doctor, baselines, report formats, diagnostics and exit codes.
---

# CLI reference

Every command and flag of the `archetype` command line tool. For settings you can store in a file, see [Configuration](configuration.md).

## Commands

| Command | Purpose |
|---|---|
| `archetype --version` | Print the installed version. |
| `archetype init [path]` | Generate a starter `architecture.py`. |
| `archetype init [path] --infer` | Generate rules that already pass from the current import graph. See [Inferring rules from your code](rules.md#inferring-rules-from-your-code). |
| `archetype init [path] --dry-run` | Print the generated `architecture.py` instead of writing it. |
| `archetype add --list` | List the curated rule templates. See [Rule templates](templates.md). |
| `archetype add <template> --info` | Show the layout a template expects and each rule it adds. |
| `archetype add <template> [path]` | Add a template's rules to `architecture.py`, creating it if needed. Existing rules are kept. |
| `archetype add <template> [path] --package <name>` | Apply the rules to `<name>` instead of the detected package. |
| `archetype add <template> [path] --dry-run` | Print the rules that would be added instead of writing them. |
| `archetype add <template> [path] --force` | Replace an installed template's block with a fresh copy. |
| `archetype add <template> [path] --keep-missing` | Keep patterns that match no module yet, and the rules that need them, instead of commenting them out. |
| `archetype migrate import-linter [path]` | Write `architecture.py` from import-linter contracts. See [Coming from import-linter](migrating-from-import-linter.md#translate-your-contracts-automatically). |
| `archetype migrate import-linter [path] --config <file>` | Read the import-linter configuration from `<file>` instead of the one import-linter would pick. |
| `archetype migrate import-linter [path] --dry-run` | Print the generated `architecture.py` instead of writing it. |
| `archetype check [path]` | Load `architecture.py` and run all registered rules. |
| `archetype check [path] --group <name>` | Run only rules in one group. |
| `archetype check [path] --rule <name>` | Run only the named rule. Can be repeated. |
| `archetype check [path] --format json` | Emit machine-readable JSON report output. |
| `archetype check [path] --format sarif` | Emit SARIF 2.1.0 output for code scanning integrations. |
| `archetype check [path] --quiet` (or `-q`) | Show only failures and warnings (`--no-quiet` overrides `quiet = true` in the config file). |
| `archetype check [path] --strict` | Exit `1` when any rule warns, including patterns that match no modules, or when part of the project isn't analyzed (`--no-strict` overrides `strict = true` in the config file). |
| `archetype check [path] --no-cache` | Force a fresh import graph rebuild (`--cache` turns the cache back on when the config file disables it). |
| `archetype check [path] --workers <n>` | Run rules on `n` threads at once. |
| `archetype check [path] --exclude <pattern>` | Exclude paths from analysis and reporting. |
| `archetype check [path] --changed-from <ref>` | Report only violations in Python files changed since the branch left a Git ref, including uncommitted and untracked files. |
| `archetype check [path] --write-baseline <file>` | Write the current violations to a baseline file. |
| `archetype check [path] --baseline <file>` | Suppress matching baseline violations. |
| `archetype check [path] --github-annotations` | Emit GitHub Actions inline annotation commands. |
| `archetype check [path] --record-trend <file>` | Append this run's violation counts to a trend history file. See [Trend reporting](#trend-reporting). |
| `archetype doctor [path]` | Explain detected project layout, graph, config, cache, and rule context. |
| `archetype graph [path] --format mermaid\|json\|dot\|html` | Export the discovered import graph. See [Import graph export](reports.md#import-graph-export). |
| `archetype graph [path] --focus PATTERN --depth N` | Export only the modules matching `PATTERN` and those within `N` imports of them (default 1). |
| `archetype graph [path] --collapse-to N` | Merge modules into packages `N` names deep, with import counts on the edges. |
| `archetype graph [path] --highlight-violations` | Run the rules in `architecture.py` and colour the imports that break them. |
| `archetype cache clear [path]` | Delete the project's saved import graph. See [Caching](concepts.md#caching). |
| `archetype trend <file> --format text\|json` | Show violation counts recorded over time. See [Trend reporting](#trend-reporting). |
| `archetype install-hook [path]` | Install or update a managed Git pre-commit hook. See [Pre-commit hook](integrations.md#pre-commit-hook). |
| `archetype completion [bash\|zsh\|fish]` | Print a shell completion script (auto-detects your shell if omitted). See [Shell completion](integrations.md#shell-completion). |
| `archetype ai setup [path]` | Configure the optional AI endpoint and model in a user-level file. |
| `archetype ai interview [path]` | Answer senior questions and generate validated architecture rules. |

Common check flag examples:

```bash
# Run only rules in one group
archetype check . --group "Layer boundaries"

# Run specific rules by name:
archetype check . --rule "no import cycles" --rule "core layers are ordered"

# Emit machine-readable JSON
archetype check . --format json

# Emit SARIF for code scanning integrations
archetype check . --format sarif > archetype.sarif

# Show only failures and warnings
archetype check . --quiet

# Fail on warnings too (recommended in CI)
archetype check . --strict

# Ignore the import graph cache and rebuild from source
archetype check . --no-cache
```

## Example output

What Archetype prints for the three outcomes you will actually see.

### A passing run

Every rule holds. Each group reports its own tally, and the run exits `0`:

```text
Boundaries
==========
  ✓ api-must-not-import-db
  ✓ services-must-not-import-api
  2 passed, 0 failed

Cycles
======
  ✓ no-import-cycles
  1 passed, 0 failed

Internals
=========
  ✓ internal-helpers-stay-private
  1 passed, 0 failed
Summary: 4 passed, 0 failed, 0 warned, 0 skipped, 4 total rules.
```

### A failing run

Each violation names the file and line of the offending import, and the
module it resolved to. The run exits `1`:

```text
Boundaries
==========
  ✗ api-must-not-import-db
    - myapp/api/routes.py:2
        imports myapp.db.session
  ✓ services-must-not-import-api
  1 passed, 1 failed

Cycles
======
  ✓ no-import-cycles
  1 passed, 0 failed

Internals
=========
  ✗ internal-helpers-stay-private
    - myapp/services/reports.py:1
        imports myapp.core.internal.helpers
  0 passed, 1 failed
Summary: 2 passed, 2 failed, 0 warned, 0 skipped, 4 total rules.
```

`myapp/api/routes.py:2` is the exact import to remove, so the output can be
pasted into an editor or clicked in a terminal that linkifies paths.

### A warning run

A rule whose pattern matches no modules is reported as a warning rather than
a silent pass, with suggestions from the modules Archetype did find. This is
usually a typo or a pattern left behind after a rename:

```text
Boundaries
==========
  ⚠ controllers-must-not-import-db
    Source pattern 'myapp.controllers' matched 0 modules. Did you mean: myapp.core, myapp.core.internal.helpers, myapp.core.internal?
  0 passed, 0 failed
Summary: 0 passed, 0 failed, 1 warned, 0 skipped, 1 total rules.
```

Warnings do not fail the run by default — this example exits `0`. With
`--strict` (or `strict = true` in the config file) the same run exits `1`,
which is what you want in CI so a rule that matches nothing cannot pass
silently. See [Diagnostics](#diagnostics) for the patterns that are checked, and
[Exit codes](#exit-codes) for the full list.

## Diagnostics

Use `doctor` when a rule does not behave as expected:

```bash
archetype doctor .
```

It reports the resolved analysis scope (the packages whose modules are graphed), detected layout, package roots, Python module count, import edge count, how many of the project's own imports did not resolve (and why), module names used in more than one folder, config source, excludes, cache status, detected layers, internal packages, and whether `architecture.py` exists.

Export the import graph for debugging or documentation:

```bash
archetype graph . --format mermaid
archetype graph . --format json
archetype graph . --format html > graph.html
```

On a large project, export one module's neighbourhood with `--focus myapp.billing`, or merge modules into packages with `--collapse-to 2`. See [Import graph export](reports.md#import-graph-export).

When a source, target, allowed, layer, boundary, cycle, or naming pattern matches no modules, Archetype reports a diagnostic warning with likely suggestions. This helps catch typos and stale rules instead of silently passing them.

## Related pages

The CLI flags above map to settings and workflows documented elsewhere:

- [Configuration](configuration.md): store flags as defaults in `archetype.toml`, and set per-rule policies.
- [Exclude generated code](excluding-code.md): `--exclude` patterns and what they match.
- [How archetype works](concepts.md): supported project layouts, import kinds and caching.
- [Adopting archetype](adopting.md): `--write-baseline`, `--baseline` and `--changed-from` on an existing codebase.
- [Report formats](reports.md): the JSON and SARIF output of `--format`.

## Trend reporting

Trend reporting stores each run's violation count over time, so you can show a legacy-debt paydown rather than just today's pass or fail.

Record one entry per run, in CI or locally:

```bash
archetype check . --record-trend archetype-trend.jsonl
```

Each run appends one line and never overwrites earlier ones. It pairs well with a [baseline](adopting.md#2-freeze-what-exists-with-a-baseline).

View the recorded history:

```bash
archetype trend archetype-trend.jsonl
```

```text
Recorded at             Violations  Passed  Failed  Warned
----------------------------------------------------------
2026-01-01T00:00:00Z           340       0       1       0
2026-04-01T00:00:00Z           260       0       1       0
2026-06-01T00:00:00Z           210       0       1       0
2026-08-29T00:00:00Z            90       1       0       0

Trend (4 runs): █▆▄▁
340 -> 90 violations (down 73.5%)
```

Or get the raw series for your own dashboard/spreadsheet:

```bash
archetype trend archetype-trend.jsonl --format json
```

The trend file is a plain [JSON Lines](https://jsonlines.org/) file — one
independent JSON object per line — so a CI job can append to it without
ever reading the existing history first. Concurrent writes from parallel
CI jobs aren't guaranteed to interleave safely; record trend data from a
single job per run if that matters for your setup.

## AI Setup and Interview (Opt-In)

AI is disabled by default. Only two things contact the network, and only when you run them: `archetype ai interview --ai-draft`, and `archetype ai setup --verify`, which makes a small request to check the configuration. The questionnaire and `--answers` use no model and send nothing. Install the optional extra first:

```bash
pip install "archetype-py[ai]"
```

Configure it once; settings live in a user-level file (`%APPDATA%\archetype\ai.toml` on Windows, `~/.config/archetype/ai.toml` elsewhere; `ARCHETYPE_AI_CONFIG` overrides this path):

```bash
archetype ai setup
archetype ai setup --show
archetype ai setup --reset
```

No API key is stored. Export the key in the environment variable named by `api_key_env` (`ARCHETYPE_AI_API_KEY` by default); `archetype ai setup` prints the bash (`export`) and PowerShell (`$env:`) forms. Project files (`archetype.toml` or `pyproject.toml`) are not read for AI settings, so a repository cannot redirect requests or capture the key. Any OpenAI-compatible endpoint works; set `base_url`, `model`, and optionally `timeout_seconds`.

Generate rules from senior policy:

```bash
archetype ai interview .
archetype ai interview . --template > answers.toml
archetype ai interview . --answers answers.toml --dry-run
archetype ai interview . --answers answers.toml --append
archetype ai interview . --ai-draft "the api layer must never import the db layer"
```

`--ai-draft` sends the policy text plus the contents of `architecture.py`, `ARCHITECTURE.md` and `docs/ARCHITECTURE.md` (those that exist) to the configured endpoint.

Generated rules use the public API and are executed against the project's real import graph before they are written. Rules that raise errors are refused. With `--append`, new rules never reuse a rule name already in the file (a numeric suffix is added), and only the new rules decide whether the file is written: existing violations in rules that were already there do not block it. A questionnaire rule that names missing modules or already fails is flagged: `--dry-run` still exits `0` for them, but writing them asks for confirmation, and `--allow-flagged` is required when answers come from a file or there is no terminal. `--ai-draft` turns one plain-English policy into a single rule; unsafe drafts are rejected before execution, and an AI-drafted rule that names a missing module is rejected, not flagged.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | No rule failed, and no rule warned when `--strict` is on. Rules that only warned (`@warn`, `"warning"` policy, unmatched patterns) or were skipped don't change this by default. |
| `1` | At least one rule failed, at least one rule warned under `--strict`, or archetype couldn't run. |

Use `--strict` (or set `strict = true` in the config file, see [Configuration](configuration.md#strict)) in CI. Without it, a rule whose pattern matches no modules because of a typo only warns and still exits `0`, so CI stays green while the rule checks nothing.

A rule fails when it finds violations, and also when it raises an exception: the report shows `Rule error: <message>` under the rule. With `--baseline`, only violations missing from the baseline count.

Archetype couldn't run when it prints an `Error: ...` line to stderr instead of a report, for example when:

- `architecture.py` is missing, or raises an exception while it's imported
- `archetype.toml` or the baseline file is invalid
- no Python modules are found under the given path
- at least as many of the project's own imports fail to resolve as resolve, because the code imports its modules from another folder than the one analyzed (see [troubleshooting](faq.md#error-n-imports-of-the-projects-own-modules-did-not-resolve))
- `--changed-from` names a Git ref that doesn't exist

Both cases exit with `1`, so CI fails either way. See [troubleshooting](faq.md#troubleshooting) for the common errors.

## Troubleshooting

Common problems and their fixes are collected in [FAQ and troubleshooting](faq.md#troubleshooting).

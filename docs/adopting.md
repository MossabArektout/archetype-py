---
seo_title: 'Add Architecture Tests to a Legacy Python Codebase | archetype'
description: >-
  Turn on architecture rules in a large Python codebase without fixing everything first: start green with baselines, check changed files, tighten over time.
---

# Adopting archetype in an existing codebase

A large codebase almost never passes a new architecture rule on day one. You don't have to fix everything before turning archetype on. This guide shows a rollout that starts green and gets stricter over time.

```mermaid
flowchart LR
    A["1. Infer rules"] --> B["2. Baseline old violations"]
    B --> C["3. Run in CI"]
    C --> D["4. Tighten gradually"]
    D --> E["5. Track progress"]
```

## 1. Start from the code you have

Instead of writing rules from a diagram that may no longer be true, let archetype describe the architecture you actually have:

```bash
archetype init . --infer
```

It detects layers, independent packages, private `internal` packages and import cycles, and writes an `architecture.py` with rules that pass today. Problems that already exist become `@warn` rules, so they're reported without failing the build. Review the file before committing it; every rule is commented with the evidence behind it.

See [Inferring rules](rules.md#inferring-rules-from-your-code) for how inference decides.

## 2. Freeze what exists with a baseline

If you write stricter rules than inference would, some will fail on existing code. A baseline records today's violations so only new ones fail:

```bash
archetype check . --write-baseline archetype-baseline.json
```

Commit the baseline file, then check against it everywhere:

```bash
archetype check . --baseline archetype-baseline.json
```

Old violations are suppressed, and anything new fails with exit code `1`. As you fix old violations, regenerate the baseline so it shrinks with the code.

!!! tip

    Moving an import to a different line does not require a new baseline. Adding another import of the same module still counts as a new violation. See [how baselines match](concepts.md#baselines).

## 3. Run it in CI from day one

A rule set that passes, with a baseline, can block pull requests immediately without blocking anyone's existing work. Add it to CI now, so new problems stop arriving while you work on the old ones. See [CI and integrations](integrations.md).

For large repositories, check only what a pull request changed:

```bash
archetype check . --changed-from origin/main
```

Only violations in files changed since your branch left `origin/main` are reported, including changes you haven't committed yet and new files Git doesn't track. It works when the project is in a subdirectory of the repository too. Cycle and transitive-dependency violations are reported when any file along the path changed.

## 4. Tighten gradually

Several tools let you introduce a strict rule without a big-bang cleanup.

**Warn first.** `@warn` reports violations without failing the run:

```python
@rule("services-must-not-import-api")
@warn
def services_must_not_import_api() -> None:
    imports("myapp.services").must_not_import("myapp.api")
```

**Fail on a set date.** `@escalate` warns until a deadline, then fails automatically. Nobody has to remember to flip it:

```python
@rule("no-legacy-imports")
@escalate(warn_until="2027-06-30")
def no_legacy_imports() -> None:
    imports("myapp").must_not_import("myapp.legacy")
```

**Apply to new code only.** `@since` only reports violations in files changed after a date, so old files are left alone until someone touches them:

```python
@rule("recent-code-must-not-use-legacy")
@since("2026-01-01")
def recent_code_must_not_use_legacy() -> None:
    imports("myapp.api").must_not_import("myapp.legacy")
```

Combine `@since` with `@warn` or `@escalate` in either order: only violations in recent files are reported, and those remain warnings during the warning period.

`@since` reads Git history, so CI needs the full history (`fetch-depth: 0` in `actions/checkout`).

**Start with a smaller scope.** A rule for one package passes sooner than a rule for the whole codebase:

```python
@rule("no-cycles-in-services")
def no_cycles_in_services() -> None:
    no_cycles("myapp.services")
```

**Change severity without editing rules.** Per-rule policies in `archetype.toml` override a rule's severity, which helps when the rules come from a [shared package](rules.md#shared-inheritable-rule-packs):

```toml title="archetype.toml"
[rules]
"services-must-not-import-api" = "warning"
```

## 5. Track progress

Show the team that the numbers are going down. Record each run's violation count:

```bash
archetype check . --record-trend archetype-trend.jsonl
```

Then view the history with `archetype trend archetype-trend.jsonl`, which prints each run's counts and a sparkline of the trend. See [Trend reporting](usage.md#trend-reporting).

## Route violations to their owners

If the repository has a `CODEOWNERS` file, archetype tags each violation with the team that owns the file, in text, JSON, SARIF and pull request annotations. Large codebases need this so each fix lands with the right team. See [CODEOWNERS integration](integrations.md#codeowners-integration).

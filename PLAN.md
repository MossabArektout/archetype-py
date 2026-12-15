# Plan: opt-in LLM integration for archetype-py (issue #150)

## Rules for the coding agent

- Do **only the task you are asked to do**. Stop when its "Done when" is met.
- Read every file before changing it. Do not guess APIs.
- Never make a real LLM request. Tests use a fake transport and no network.
- Do not change anything under `archetype/analysis/`, `dsl/`, `rules/`, or the behaviour of `archetype check`.
- Never change or delete a test that existed upstream. AI tests (`tests/test_ai_*.py`) may be changed **only** where this plan removes or changes the behaviour they assert. List every such change in your report.
- `archetype/ai/` must never import `archetype.check`.
- After each task, `pytest` and `archetype check .` must pass. Then commit, staging files by name. Never commit `PLAN.md`. Never push.
- If something in the code does not match this plan, stop and ask.
- Report at the end: files changed, tests added or changed, test count, anything unsure.

## Current state

- Branch `ai-setup-interview`, created from upstream `main` (v0.7.1).
- `archetype/ai/` and `tests/test_ai_*.py` were copied from `ai-wip`, and `ai` is registered at the end of `archetype/check.py`.
- Expected baseline: 585 tests pass, `archetype check .` is 6/6. Run both before Task 1. If they differ, stop.
- `README.md` and `docs/usage.md` changes are still only on `ai-wip`.

## Requirements from the maintainer

1. Optional extra `archetype-py[ai]`; core stays dependency-free; a clear install message without it.
2. No default provider. Keys come from environment variables. Nothing leaves the machine unless the user runs an `ai` command.
3. `interview` writes plain `architecture.py` using only the public API, runs it against the real import graph before saving, and flags rules that name missing modules or fail on current code.
4. Review is advisory by default; findings naming a file, line or rule that does not exist are dropped.
5. Two PRs: setup + interview, then review.

---

# PR 1: setup + interview

## Task 1: remove review code from this branch

`ai-wip` keeps the copy for PR 2.

- Create `ai/standards.py` and move `load_standards` there from `ai/review.py`. `interview --ai-draft` needs it.
- Delete `ai/review.py` and `tests/test_ai_review.py`.
- `ai/__init__.py`: remove the review imports and exports.
- `ai/commands.py`: remove the `review` command and its imports, `setup --strict/--fail-on` and their prompts and `--show` lines, the "Next: archetype ai review ." message, and review wording in help text.
- `ai/config.py`: remove `strict`, `fail_on`, `max_snippet_chars`, `max_files`, `VALID_FAIL_ON`.
- `ai/prompts.py`: keep only `build_rule_draft_messages` and what it uses.
- Tests: remove review tests and assertions about the removed settings.

**Done when:** `archetype ai --help` lists only `setup` and `interview`, and checks pass.

## Task 2: configuration security (highest priority)

Two confirmed bugs: a repository's `[ai]` table can set `base_url` and `api_key_env`, so a hostile repo can receive the user's secrets; and `ai setup` saves those repo values permanently into the user config.

First write tests for both and see them fail. Then:

- `load_ai_config` must **not read project files at all**. Remove `_project_ai_table` and the `project_root` parameter, and update callers.
- No default `base_url` or `model`. Remove `DEFAULT_BASE_URL`, `DEFAULT_MODEL` and the `provider` field. If either is unset when a request is needed, say to run `archetype ai setup`.
- The key comes only from the environment variable named by `api_key_env` (default `ARCHETYPE_AI_API_KEY`). Remove `api_key` from the user file, `--api-key`, the key prompt and `allow_secret`. `--reset` only disables AI.
- `setup` starts from the user file and command-line flags only. It must not save values taken from environment variables.
- Refuse an `http://` base URL unless the host is `localhost`, `127.0.0.1` or `::1`.
- `setup` prints how to set the key, for bash (`export`) and PowerShell (`$env:`).
- Remove the `gpt-4o-mini` example from help text.

**Done when:** a hostile `archetype.toml` or `pyproject.toml` changes nothing, the saved config never holds a key, and checks pass.

## Task 3: optional extra

- `pyproject.toml`: add `ai = ["httpx>=0.27"]` under optional dependencies and `httpx>=0.27` to `dev`. Core `dependencies` stay unchanged.
- `constraints-minimum.txt`: pin `httpx==0.27.0`.
- `ai/client.py`: replace the `urllib` transport with `httpx`, imported inside the function. Keep the injectable transport signature. Do not follow redirects.
- Add one helper that raises `click.ClickException` containing `pip install "archetype-py[ai]"` when httpx cannot be imported. Call it first in `setup` and `interview`.

**Tests:** with `sys.modules["httpx"] = None`, each `ai` command exits non-zero with that message, while `--help` and `check` still work.

**Done when:** checks pass, including after `pip install -e ".[dev]" -c constraints-minimum.txt`.

## Task 4: never execute unchecked AI code

Today `draft_rule_with_ai` executes whatever the model returns. Add `ai/safety.py`, which inspects source with `ast` before anything runs it.

Allowed, and nothing else:
- Module docstring, `from __future__ import annotations`.
- `from archetype import ...` / `from archetype.rules import ...`, without aliases, limited to: `rule`, `group`, `imports`, `module`, `layers`, `no_cycles`, `independent`, `public_api`, `deprecated`, `classes_in`, `functions_in`.
- Functions, at top level or inside `with group("<string>"):` (the existing generator emits these).
- Each function: no arguments, exactly one decorator `@rule("<string>")`, return annotation absent or `None`.
- Function body: docstring and call expressions only. Each chain starts at an allowed DSL name. Methods allowed: `must_not_import`, `must_not_depend_on`, `must_only_import_from`, `max_depth`, `fan_in_at_most`, `fan_out_at_most`, `are_ordered`, `are_adjacent`, `only_imported_within`, `enforce`, `all_match`, `must_include`. Arguments are literals or lists/tuples of literals.

Also:
- Call the check in `draft_rule_with_ai` after removing code fences and **before** validation. A draft must contain exactly one rule.
- Update `build_rule_draft_messages` and the two full-import constants to drop `warn`, `skip`, `since`, `escalate`.

**Tests:** reject `import os`, `__import__(...)`, `open(...)`, dunder access, extra decorators, default arguments, f-strings, top-level calls. Accept every kind of rule `generate_rules` produces. With a fake model returning code that writes a file, assert the file is never created.

## Task 5: validate against the real graph

Confirmed bug: a rule naming modules that do not exist is printed as `ok`.

In `ai/interview.py`, make `validate_generated_source` use the public runner:

- Write the source to a file in a temporary directory outside the project.
- Call `archetype.run(root, rules=file, use_cache=False, config=False, exclude=..., include_type_checking=...)`, taking the last two from `load_check_config(root)`. This handles `src/` layouts.
- Turn any exception while loading the file (syntax error, import error, duplicate rule name) into a clean `ValueError`.
- Classify each result in this order: `ERROR` (`result.error`), `MISSING` (any `result.violation_context` entry contains "matched 0 modules"), `FAILS` (violations), `OK`. Show the messages for `MISSING`.

| Status | Questionnaire rules | AI-drafted rule |
|---|---|---|
| OK | write | write |
| MISSING | flag, confirm before writing | reject |
| FAILS | flag, confirm before writing | flag, confirm before writing |
| ERROR | refuse | reject |

- Without a terminal, or with `--answers`, writing flagged rules requires a new `--allow-flagged` option.
- Remove `--no-validate`.
- `--dry-run` also validates. It exits 0 for flagged rules and non-zero for `ERROR`. Print report lines prefixed with `# ` so the output stays valid Python.
- `--append` validates the **merged** file.
- Never overwrite an existing file without `--force` or an interactive yes.

**Tests:** each table row, a `src/` layout, a duplicate rule name on append, an existing `architecture.py` that imports a local helper module.

## Task 6: self-rules, docs, PR

- `architecture.py`: add a rule that `archetype.analysis`, `archetype.dsl`, `archetype.rules`, `archetype.plugin` and `archetype.api` must not import `archetype.ai`.
- Docs: see the old text with `git diff upstream/main...ai-wip -- README.md docs/usage.md`. Rewrite by hand on this branch for `setup` and `interview` only: install command, env-var keys, no stored keys, no project-file settings, no review.
- Run `python scripts/generate_pypi_md.py`. Update `CHANGELOG.md`.
- Draft the PR description in chat (do not open the PR): what and why, `Refs #150`, `httpx` as the extra's dependency, how to test, and that AI assistance was used (CONTRIBUTING.md requires it).

**Done when:** `pytest`, `archetype check .`, `python scripts/generate_pypi_md.py --check` and the minimum-dependency install all pass, and `git diff upstream/main` contains no review code. CI also runs Windows and Python 3.11 to 3.14, so avoid POSIX-only paths in tests.

---

# PR 2: review (start only after PR 1 merges)

New branch from updated `upstream/main`. Bring `ai/review.py`, the review parts of `prompts.py` and `commands.py`, and the review tests from `ai-wip`. Use `ai/standards.py` for `load_standards`.

## Task 7: settings and context

- Restore `strict`, `fail_on`, `max_files`, `max_snippet_chars`. A project file may set **only** these four; anything else is ignored with a warning.
- Use `archetype.analysis.git_utils.get_files_changed_from`. Reject refs starting with `-`.
- `--file` paths must resolve inside the project.
- Get rule names and current violations from `archetype.run(path, use_cache=False)`. Without `architecture.py`, stop and suggest `archetype ai interview`.
- Record the last line sent for each file. Before sending, print the endpoint host and file count.

## Task 8: strict finding filter

Keep a finding only if: `file` is one of the files sent; `line` is an integer from 1 to the last line sent for it; `rule` exactly equals a registered rule name. Drop the rest and report count and reasons. Put the valid rule names in the prompt. The hard questions only guide the model. Remove the free-form `questions[]`, and label `summary` as unverified.

**Tests:** fabricated file, line 0, line past truncation, unknown rule, path traversal, everything dropped.

## Task 9: gating and docs

Exit 0 by default. Exit 1 only when strict is on and a surviving finding meets `fail_on`. `--fail-on` alone only sets the threshold. `archetype check` is unchanged. Update docs and changelog.

---
seo_title: 'Python Architecture Checks in CI, pre-commit and pytest'
description: >-
  Run archetype architecture checks in GitHub Actions, GitLab CI, Azure Pipelines, Jenkins, CircleCI, pre-commit hooks and pytest.
---

# CI and integrations

Running Archetype in CI, in Git hooks, and in pytest.

## GitHub Actions

The simplest way to run Archetype in GitHub Actions is the composite
action published from this repository — one line instead of a full job
definition, checkout and Python setup included.

```yaml
name: Architecture

on:
  pull_request:
  push:
    branches: [main]

jobs:
  archetype:
    runs-on: ubuntu-latest
    steps:
      - uses: MossabArektout/archetype-py@v0.8.1
```

Inputs (all optional):

| Input | Default | Purpose |
|---|---|---|
| `path` | `.` | Path to the project to check. |
| `python-version` | `3.x` (the newest stable Python) | Python version to run Archetype with. Archetype parses your code with it, so it must be at least as new as the syntax your code uses. |
| `version` | the action's version | The `archetype-py` version to install, such as `1.0.0`, or `latest` for the newest release. |
| `args` | *(none)* | Extra arguments appended to `archetype check`, e.g. `--format json`. |
| `github-annotations` | `true` | Emit inline PR annotations when supported. |
| `checkout` | `true` | Set to `false` if your job already has its own `actions/checkout` step. |
| `fetch-depth` | `0` | Git history depth; keep full history if you use `--changed-from` or `@since`. |

```yaml
- uses: MossabArektout/archetype-py@v0.8.1
  with:
    path: backend/
    args: --format json
```

The action is versioned with the package: every release tag from `v0.6.0`
onward can be used as the ref, so bump it the same way you would any other
dependency. Its definition lives in [`action.yml`](https://github.com/MossabArektout/archetype-py/blob/main/action.yml) at the root
of this repository, so `main` is always the newest unreleased behavior and
tagged releases are what's safe to depend on in CI. The tag also decides
which `archetype-py` is installed: `@v1.0.0` installs 1.0.0 from PyPI, so
upgrading the action is the only thing that upgrades archetype. Set
`version: latest` to always get the newest release instead. Tags up to
`v0.7.1` predate this and install the newest release unless `version` is set.

<details>
<summary>Or, define the job by hand (equivalent, more control)</summary>

```yaml
name: Architecture

on:
  pull_request:
  push:
    branches: [main]

jobs:
  archetype:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: python -m pip install archetype-py
      - run: archetype check .
```

Inline PR annotations:

```yaml
- run: archetype check . --github-annotations
```

</details>

## GitLab CI

The command is the same as anywhere else — install Archetype, then run
`archetype check .`. Only the surrounding job syntax differs:

```yaml
archetype:
  image: python:3.11
  stage: test
  script:
    - python -m pip install archetype-py
    - archetype check .
  rules:
    - if: '$CI_PIPELINE_SOURCE == "merge_request_event"'
    - if: '$CI_COMMIT_BRANCH == "main"'
```

## Azure Pipelines

```yaml
trigger:
  branches:
    include:
      - main

pr:
  branches:
    include:
      - main

pool:
  vmImage: ubuntu-latest

steps:
  - task: UsePythonVersion@0
    inputs:
      versionSpec: "3.11"
  - script: |
      python -m pip install archetype-py
      archetype check .
    displayName: "Run Archetype"
```

## Jenkins

Install archetype into a virtual environment inside the workspace, so the build doesn't need write access to the system Python:

```groovy title="Jenkinsfile"
pipeline {
    agent { docker { image 'python:3.12' } }
    stages {
        stage('Architecture') {
            steps {
                sh 'python -m venv .venv'
                sh '.venv/bin/pip install archetype-py pytest'
                sh '.venv/bin/pytest architecture.py --junitxml=archetype-junit.xml'
            }
        }
    }
    post {
        always {
            junit 'archetype-junit.xml'
        }
    }
}
```

This runs the rules through the [pytest plugin](#pytest), so Jenkins lists each rule as a test case, grouped by rule group. To get the plain report instead, replace the last `sh` step with `sh '.venv/bin/archetype check .'` and drop the `post` block.

## CircleCI

```yaml title=".circleci/config.yml"
version: 2.1

jobs:
  architecture:
    docker:
      - image: cimg/python:3.12
    steps:
      - checkout
      - run: pip install archetype-py pytest
      - run: mkdir -p test-results && pytest architecture.py --junitxml=test-results/archetype.xml
      - store_test_results:
          path: test-results

workflows:
  check:
    jobs:
      - architecture
```

As with Jenkins, running through pytest shows each rule in CircleCI's test results. `archetype check .` works too, if you only need the job to pass or fail.

## Pre-commit hook

Archetype can catch violations before a commit is created, not after it reaches CI. There are two ways to wire this up: the [pre-commit framework](https://pre-commit.com/) (recommended if your project already uses it), or Archetype's own built-in hook installer.

### Using the pre-commit framework

Archetype ships a [`.pre-commit-hooks.yaml`](https://github.com/MossabArektout/archetype-py/blob/main/.pre-commit-hooks.yaml) manifest, so it can be added to `.pre-commit-config.yaml` like any other tool:

```yaml
repos:
  - repo: https://github.com/MossabArektout/archetype-py
    rev: v0.8.1 # use the latest tag
    hooks:
      - id: archetype
```

Then install the hook and run it:

```bash
pre-commit install
pre-commit run archetype --all-files
```

The hook runs `archetype check` against the repository root on every commit (it does not accept a `--changed-from`-style per-file mode, since rules need the full import graph). `pre-commit` installs Archetype into its own managed environment, so your project's virtualenv does not need Archetype installed for the hook to work.

### Using the built-in installer

If you don't use the pre-commit framework, Archetype can install a managed Git hook directly:

```bash
archetype install-hook .
```

```
Installed pre-commit hook at /path/to/project/.git/hooks/pre-commit
Hook command: archetype check /path/to/project
```

The hook is written to the repository's `pre-commit` hook path and made executable. The installed block runs `archetype check` on the folder you pass, so every commit is checked against the full project, not only the staged files.

In a monorepo, run the command once for each project. The hook keeps the projects already installed and checks them all:

```bash
archetype install-hook services/orders
archetype install-hook services/billing
```

To stop checking a project, delete its `archetype check` line from the hook.

### Verifying the hook

Make a commit. A clean project reports its summary and the commit proceeds:

```
$ git commit -m "add service layer"
Summary: 1 passed, 0 failed, 0 warned, 0 skipped, 1 total rules.
[main 1a2b3c4] add service layer
```

A commit that breaks a rule prints the violation and is rejected:

```
$ git commit -m "add cycle"
Cycles
======
  ✗ no-cycles
    - myapp/a.py:1
        imports myapp.b
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

The commit is not created. Use `git commit --no-verify` to bypass the hook deliberately.

### Requirements and behaviour

`archetype` must be available on `PATH` for the hook to run. The hook checks this first and fails the commit with a clear message rather than passing silently:

```
archetype: CLI not found on PATH. Install archetype to run checks.
```

If you install Archetype into a virtualenv, that environment must be active when you commit, or Git tools that run outside it will not find the CLI.

The command is safe to re-run and reports what it did:

| Situation | Result |
| --- | --- |
| No hook present | `Installed pre-commit hook at ...` |
| Archetype block already current | `Archetype pre-commit hook already installed at ...` |
| Archetype block present but outdated | `Updated Archetype block in pre-commit hook at ...` |
| Some other hook already present | `Appended Archetype block to existing pre-commit hook at ...` |

Archetype only owns the region between its markers, so an existing hook is preserved:

```sh
# >>> archetype pre-commit hook >>>
...
# <<< archetype pre-commit hook <<<
```

Because the block is appended, an existing hook that exits before reaching it will prevent the Archetype check from running. If your hook ends with an explicit `exit`, move the Archetype block above it.

To uninstall, delete that block from `.git/hooks/pre-commit` (or delete the file if Archetype is its only content). Running the command outside a Git repository exits with status `1`:

```
Error: Unable to resolve git hooks path: fatal: not a git repository (or any of the parent directories): .git
```

## Pytest

Archetype ships a pytest plugin that is registered automatically when the package is installed. pytest collects every `architecture.py` it finds and runs each rule as a test item, so architecture rules run wherever your test suite already runs.

```console
$ pytest -v
...
architecture.py::Layers::layers-are-ordered PASSED                [ 33%]
architecture.py::Layers::api-must-not-import-db PASSED            [ 66%]
architecture.py::Cycles::no-import-cycles PASSED                  [100%]
```

Each item is named `architecture.py::<group>::<rule>`, or `architecture.py::<rule>` for rules outside a group, so you can select them with `-k` like any other test:

```bash
pytest -k "no-import-cycles"
```

How rule outcomes map to pytest outcomes:

| Rule outcome | pytest outcome |
|---|---|
| Passed | passed |
| Failed (violations, an error, or a timeout) | failed, with each violation's file and line in the report |
| Warning-only (`@warn`, `@escalate` before its date, or a `"warning"` policy) with violations | xfailed |
| `@skip`, or an `"off"` policy | skipped |

Per-rule policies from [`archetype.toml` or `[tool.archetype]`](configuration.md#rules) apply. In a monorepo, each `architecture.py` is checked against the project in its own folder.

To run pytest without the architecture rules, disable the plugin with `pytest -p no:archetype`.

!!! warning "Check `testpaths`"
    pytest only collects files under the folders it searches. If your configuration sets `testpaths = ["tests"]`, the rules in `architecture.py` are never collected, and pytest passes without checking them. Add the file to `testpaths`:

    ```toml title="pyproject.toml"
    [tool.pytest.ini_options]
    testpaths = ["tests", "architecture.py"]
    ```

    Passing the file explicitly, as in `pytest architecture.py`, also works.

## Editors

Archetype has no editor extension of its own. Through the pytest plugin, editors that run pytest show each rule as a test, with a button to run it and its violations in the output.

- **VS Code**: enable pytest in the Python extension (`"python.testing.pytestEnabled": true`). The rules appear in the Testing view under `architecture.py`.
- **PyCharm**: set the default test runner to pytest (Settings → Tools → Python Integrated Tools). Right-click `architecture.py` and choose *Run 'pytest in architecture.py'*.

In both, make sure `architecture.py` is inside your pytest `testpaths` (see above), or the editor won't find the rules.

To see violations as problems in the editor instead, write a SARIF report and open it in a SARIF viewer, such as Microsoft's SARIF Viewer extension for VS Code:

```bash
archetype check . --format sarif > archetype.sarif
```

## CODEOWNERS integration

A generic "CI failed" tells whoever opened the PR that something broke, not
who is actually responsible for the module involved. If a
[`CODEOWNERS`](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners)
file exists, Archetype reads it automatically — no separate ownership file
to maintain — and routes each violation to the team or user who owns the
affected path:

```text
General
=======
  ✗ api-must-not-import-db
    - myapp/api/users.py:7
        imports myapp.db.internal.session
        owner: @acme/data-team
```

The owner also appears in JSON (`owners`), SARIF (`properties.owners`), and
GitHub Actions inline annotations (prefixed to the message, e.g.
`@acme/data-team: api-must-not-import-db: ...`).

Archetype checks the same locations and precedence GitHub itself uses,
relative to the Git repository root (or the project folder outside Git).
When checking a subproject, its own nested CODEOWNERS is not used and patterns
are matched against repository-relative paths:

1. `.github/CODEOWNERS`
2. `CODEOWNERS` (repository root)
3. `docs/CODEOWNERS`

Matching follows CODEOWNERS' own last-match-wins rule, same as
`.gitignore`: later patterns in the file override earlier ones for the
same path. No configuration is required — if none of the three files
exist, violations are reported exactly as before.

## Shell completion

Archetype can generate tab-completion scripts for bash, zsh, and fish using [Click's built-in completion support](https://click.palletsprojects.com/en/stable/shell-completion/).

Add the appropriate line to your shell's startup file:

```bash
# Bash: add to ~/.bashrc
eval "$(archetype completion bash)"

# Zsh: add to ~/.zshrc
eval "$(archetype completion zsh)"

# Fish: add to ~/.config/fish/config.fish
archetype completion fish | source
```

Restart your shell (or `source` the file) and completions are available for commands, options, and flags:

```bash
$ archetype ch<TAB>
check

$ archetype check --for<TAB>
--format
```

Run `archetype completion` with no argument to auto-detect your shell from `$SHELL`, or pass it explicitly (`archetype completion zsh`). Completion is regenerated by Click at your shell's own startup, so it always reflects the installed Archetype version — no separate update step is needed after upgrading.

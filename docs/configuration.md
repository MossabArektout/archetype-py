---
seo_title: 'Configure archetype in pyproject.toml or archetype.toml'
description: >-
  Set defaults for archetype check, the pytest plugin and archetype.run() in archetype.toml or a [tool.archetype] table in pyproject.toml.
---

# Configuration

Archetype works without any configuration. To set defaults for `archetype check`, `archetype.run()` and the pytest plugin, add an `archetype.toml` file at the project root, or a `[tool.archetype]` table in `pyproject.toml`.

=== "archetype.toml"

    ```toml
    packages = ["myapp"]
    exclude = ["/vendor/", "migrations"]
    workers = 4

    [rules]
    "legacy-boundary" = "warning"
    "experimental-rule" = "off"
    ```

=== "pyproject.toml"

    ```toml
    [tool.archetype]
    packages = ["myapp"]
    exclude = ["/vendor/", "migrations"]
    workers = 4

    [tool.archetype.rules]
    "legacy-boundary" = "warning"
    "experimental-rule" = "off"
    ```

## Where settings come from

When `archetype.toml` exists, archetype reads only that file, and ignores `[tool.archetype]` in `pyproject.toml`. Otherwise it reads `[tool.archetype]`, if present.

Settings apply in this order, highest first:

1. Command line flags, or arguments passed to `archetype.run()`
2. The configuration file
3. Built-in defaults

The settings can sit at the top of the file, as above, inside a `[defaults]` table, or inside a `[check]` table (`[tool.archetype.defaults]` and `[tool.archetype.check]` in `pyproject.toml`). You can mix them. When the same setting appears in more than one place, the last one in this list wins:

1. The top of the file
2. `[defaults]`
3. `[defaults.check]`
4. `[check]`

For example, `workers = 2` at the top and `workers = 4` in `[check]` gives 4 workers. A table only overrides the settings it sets, so a top-level `format` still applies when `[check]` only sets `strict`.

## Settings

| Setting | Type | Default | Command line equivalent |
|---|---|---|---|
| [`packages`](#packages) | string or list of strings | auto-detected | none |
| [`exclude`](#exclude) | string or list of strings | none | `--exclude` |
| [`format`](#format) | `"text"`, `"json"` or `"sarif"` | `"text"` | `--format` |
| [`quiet`](#quiet) | boolean | `false` | `--quiet` / `--no-quiet` |
| [`strict`](#strict) | boolean | `false` | `--strict` / `--no-strict` |
| [`group`](#group) | string | all groups | `--group` |
| [`workers`](#workers) | integer, 1 or more | `1` | `--workers` |
| [`cache`](#cache) | boolean | `true` | `--cache` / `--no-cache` |
| [`include_type_checking_imports`](#include_type_checking_imports) | boolean | `false` | none |
| [`[rules]`](#rules) | table of policies | every rule is `"error"` | none |

An invalid value stops archetype with an error that names the setting. An unknown key, such as a typo, prints a warning to stderr that names the table and suggests the closest setting, for example `Warning: unknown key 'workrs' in [tool.archetype]. Did you mean 'workers'?`. Archetype still runs.

### `packages`

The packages that make up the project. Only modules inside them become part of the import graph, so root scripts (`architecture.py`, `setup.py`, `conftest.py`, `noxfile.py`) and `tests/` no longer show up as modules or produce false import cycles.

```toml
packages = ["myapp"]
```

Names are dotted module names. A `src/myapp` path is accepted too and is read as `myapp`.

When `packages` is not set, Archetype reads the package declaration from `pyproject.toml` written by hatch (`[tool.hatch.build]` or `[tool.hatch.build.targets.wheel]`), setuptools (`[tool.setuptools]` or `[tool.setuptools.packages.find]`), poetry (`[tool.poetry]`) or uv (`[tool.uv.build-backend]` `module-name`). If none of those is present, it falls back to the top-level packages, namespace directories and modules, leaving out tooling such as `setup.py`, `conftest.py` and `noxfile.py`. When the layout is ambiguous (for example a setuptools `find` with `where` but no `include`, or a poetry `include` such as `**/*.py`), the whole root is scanned instead of risking dropped code. Projects without a detectable package keep the previous behavior, so the whole root is scanned.

`archetype doctor` prints the resolved scope.

### `exclude`

Paths to leave out of the import graph and the report, such as generated code, vendored dependencies or migrations. `excludes` is accepted as another name.

```toml
exclude = ["/vendor/", "migrations", "*/generated/*.py"]
```

Patterns are matched against paths relative to the project root, with `/` as the separator:

| Pattern | Leaves out |
|---|---|
| `migrations` | Any file or folder named `migrations`, at any depth. |
| `tests/` | Any folder named `tests`, at any depth. |
| `/vendor/` | The `vendor` folder at the project root only. A leading `/` anchors the pattern to the root. |
| `/src/myapp/legacy` | That exact path and everything under it. |
| `*/generated/*.py` | Paths matching the wildcard. `*`, `?` and `[...]` work as in shell globs. |

Hidden folders (any name starting with a dot, such as `.venv`, `.github` or `.tox`) and `venv`, `env`, `__pycache__` and `node_modules` are always skipped, and so are project template folders whose name contains `{{` or `{%`, such as `{{ cookiecutter.repo_name }}`. You don't need to list them.

### `format`

The report format of `archetype check`: `"text"` for people, `"json"` for scripts, `"sarif"` for code scanning tools. See [Report formats](reports.md).

### `quiet`

When `true`, text output shows only failing and warning rules.

### `strict`

When `true`, `archetype check` exits `1` when any rule warns, not only when a rule fails. That covers `@warn` rules, rules set to the `"warning"` policy, and patterns that match no modules (usually a typo or a stale name after a rename). Set it in CI so a rule that checks nothing cannot pass silently:

=== "pyproject.toml"

    ```toml
    [tool.archetype.check]
    strict = true
    ```

=== "archetype.toml"

    ```toml
    strict = true
    ```

`strict = true` at the top level of `[tool.archetype]` (or in a `[defaults]` table) means the same thing. The `--strict` flag turns it on for one run, and `--no-strict` turns it off again when the config file enables it. See [Exit codes](usage.md#exit-codes).

### `group`

Run only the rules defined inside `with group("..."):` with this name.

### `workers`

How many rules run at the same time, in threads. Rules only read the import graph, so they're safe to run in parallel. More workers help when you have many rules or slow custom checks.

### `cache`

When `true`, the import graph is saved in the `.archetype_cache/` folder and reused while no Python file changes. The folder ignores itself in Git, so the project's own files, `.gitignore` included, are never edited. Set it to `false` to rebuild every time. The `ARCHETYPE_CACHE_DIR` environment variable moves the cache; see [Caching](concepts.md#caching).

### `include_type_checking_imports`

Imports under `if TYPE_CHECKING:` never run, so by default rules don't check them. Set this to `true` to check them like any other import. See [Import kinds](concepts.md#import-kinds).

```toml
include_type_checking_imports = true
```

### `[rules]`

Override the severity of individual rules by name, without editing `architecture.py`. Use this for rules that come from a [shared rule package](rules.md#shared-inheritable-rule-packs), or to soften a rule while a fix is in progress.

```toml
[rules]
"legacy-boundary" = "warning"

[rules."experimental-rule"]
policy = "off"
```

| Policy | Effect |
|---|---|
| `"error"` | Violations fail the run. This is the default. |
| `"warning"` | Violations are reported, but don't fail the run or pytest. |
| `"off"` | The rule is skipped without running. |

Names must match the name passed to `@rule("...")` exactly. A name that matches no rule is reported as a warning, with the closest rule name, since its policy is never applied. Both forms above are equivalent; the table form leaves room for more options later.

`archetype.run()` accepts the same overrides as its `policies` argument, and they take precedence over the file.

## Settings in Python code

Some settings are set on the rule itself rather than in the configuration file:

| Setting | Where | Example |
|---|---|---|
| Warning-only | decorator | `@warn` |
| Skip | decorator | `@skip(reason="Refactor in progress")` |
| Only check recently changed files | decorator | `@since("2026-01-01")` |
| Warn until a date, then fail | decorator | `@escalate(warn_until="2027-06-30")` |
| Time limit | `@rule` argument | `@rule("slow-check", timeout=10)` |
| Group | context manager | `with group("Layer boundaries"):` |

See [Rule helpers](rules.md#rule-helpers).

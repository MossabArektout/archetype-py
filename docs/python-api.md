# Python API and Custom Checks

Archetype can run from your own Python code, not only from `archetype check` or pytest. You get the results back as Python objects, can check several projects in one program, and can write your own checks against the import graph.

Every class and function mentioned here is documented in full in the [API reference](api-reference.md).

- [Running checks from Python](#running-checks-from-python)
- [The `Report` object](#the-report-object)
- [Working with a `Project`](#working-with-a-project)
- [Writing a custom check](#writing-a-custom-check)
- [Checking several projects](#checking-several-projects)
- [Compatibility with `load_project()`](#compatibility-with-load_project)

## Running checks from Python

```python
import archetype

report = archetype.run(".")

if not report.passed:
    for result in report.failures:
        print(f"{result.name}: {len(result.violations)} violation(s)")
        for violation in result.violations:
            print(f"  {violation.file}:{violation.line} {violation.message}")
```

`archetype.run(path)` does what `archetype check path` does: it builds the import graph (using the cache, the `src/` layout and your exclusions), runs the rules in `path/architecture.py`, and applies the settings from `archetype.toml` or `[tool.archetype]` in `pyproject.toml`. Instead of printing a report and exiting, it returns a `Report`.

Every keyword argument is optional. An argument you pass takes precedence over the config file.

| Argument | Meaning |
|---|---|
| `rules` | Which rules to run. Defaults to `architecture.py` in `path`. Can also be the path to another rules file, a module of `@rule` functions, a single rule function, or a list of them. |
| `group` | Only run rules defined inside `with group(name):`. |
| `exclude` | Path patterns to leave out of the import graph, like `--exclude`. |
| `use_cache` | Reuse the cached import graph when no file changed. |
| `workers` | Number of threads to run rules on. |
| `policies` | Per-rule overrides: `{"rule name": "error" \| "warning" \| "off"}`. |
| `config` | Set to `False` to ignore `archetype.toml` and `pyproject.toml`. |

`run()` raises `FileNotFoundError` when there is no `architecture.py` and `ValueError` when the configuration is invalid. An exception raised *inside* a rule doesn't propagate: it is stored on that rule's result as `result.error` and counts as a failure, just like in the CLI.

Rules don't have to live in `architecture.py`:

```python
import archetype
from myorg_rules import base_rules  # a module of @rule functions

report = archetype.run("services/billing", rules=base_rules)
```

## The `Report` object

| Attribute | Contents |
|---|---|
| `report.passed` | `True` when no rule failed. Warnings and skipped rules don't fail a run, so this matches the CLI's exit code. |
| `report.results` | One `RuleResult` per rule, in definition order. Iterating over the report gives the same list. |
| `report.failures` | Results that fail the run: violations, errors or timeouts from rules that aren't warnings. |
| `report.warnings` | Results of warning-only rules that found violations. |
| `report.violations` | Every `Violation` from failing and warning rules. |
| `report.project` | The `Project` the rules ran against. |
| `report.to_dict()` | The same payload as `archetype check --format json` (see [Report Formats](reports.md)). |

Each `RuleResult` has `name`, `passed`, `warned`, `skipped`, `timed_out`, `error`, `group`, `violations` and `violation_context`. Each `Violation` has `module`, `file`, `line` and `message`.

## Working with a `Project`

A `Project` is one analyzed codebase. `run()` creates one for you, and you can also load one directly:

```python
from archetype import Project

project = Project.load(".")             # same options as run(): src_root, use_cache, exclude, include_type_checking
project.modules("myapp.api")            # module names matching a pattern
project.imports_of("myapp.api.routes")  # modules it imports directly
project.importers_of("myapp.db")        # modules that import it directly
project.import_location("myapp.api.routes", "myapp.db.session")  # (file, line)
project.import_sites("myapp.api.routes", "myapp.db.session")     # every import statement, with its kind
project.module_file("myapp.db")         # file defining the module, or None
project.graph                           # the underlying networkx.DiGraph
```

`project.graph` is a `networkx.DiGraph` whose nodes are dotted module names. An edge `a -> b` means `a` imports `b`, and has `file` and `line` attributes pointing at the import statement.

## Writing a custom check

A custom check is a normal `@rule` function that reads the import graph through `current_project()` and reports what it finds. This section covers the API; [Writing custom checks](custom-checks.md) has guidance and a cookbook of ready-made checks. It works everywhere built-in rules work: `archetype check`, pytest, `archetype.run()`, `@warn`, `@since`, `@escalate`, groups, and `archetype.toml` policies.

The simplest version returns a list of `Violation` objects. An empty list means the check passed:

```python
# architecture.py
from archetype import Violation, current_project, rule


@rule("services-import-at-most-five-modules")
def services_have_small_fan_out() -> list[Violation]:
    project = current_project()
    violations = []
    for module in project.modules("myapp.services"):
        imported = project.imports_of(module)
        if len(imported) > 5:
            file, line = project.import_location(module, imported[0])
            violations.append(
                Violation(
                    module=module,
                    file=file,
                    line=line,
                    message=f"'{module}' imports {len(imported)} modules (limit 5).",
                )
            )
    return violations
```

To stop early, or to add context lines above the violations in reports, call `fail()` instead. It raises `ArchitectureViolation`, which is what the built-in rules raise too:

```python
from archetype import current_project, fail, rule


@rule("api-only-talks-to-services")
def api_only_talks_to_services() -> None:
    project = current_project()
    violations = [...]  # build Violation objects as above
    if violations:
        fail(
            violations,
            "API modules import something other than services.",
            context=["Allowed: myapp.services.*"],
        )
```

`ArchitectureViolation` subclasses `AssertionError`, so a plain `assert` inside a rule still fails it, as before.

Point violations at a real location whenever you can: use `project.import_location(source, target)` for a violation about one import, and `project.module_file(module)` with `line=0` for a violation about a whole module. Reports, baselines, SARIF and GitHub annotations all use these locations. A violation with `line=0` is shown with its file and no line number.

For a violation about one import, also set `target` to the imported module. Text reports then read `imports <target>` under the location, and JSON and SARIF reports include it. Without a `target`, reports show your `message`:

```python
Violation(module=source, file=file, line=line, message="...", target=imported_module)
```

## Checking several projects

Each `run()` call loads its own project and keeps its own list of rules, so calls don't interfere with each other, even from different threads:

```python
from concurrent.futures import ThreadPoolExecutor

import archetype

services = ["services/billing", "services/orders", "services/shipping"]
with ThreadPoolExecutor() as pool:
    reports = dict(zip(services, pool.map(archetype.run, services)))

broken = [name for name, report in reports.items() if not report.passed]
```

To run DSL calls such as `imports(...)` against a specific project outside `run()`, for example in a notebook, make it active with `using_project()`:

```python
from archetype import Project, imports, using_project

with using_project(Project.load("services/billing")):
    imports("billing.api").must_not_import("billing.db")
```

The active project is tracked per thread and per async task, so code running elsewhere doesn't see it.

## Compatibility with `load_project()`

`load_project(path)` still works as it always has: it loads a project and makes it the default for the whole process. It now also returns the `Project`. A project made active with `using_project()` (or by `run()`) takes precedence over that default. New code should prefer `archetype.run()` or `Project.load()`, since they don't change process-wide state.

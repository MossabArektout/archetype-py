---
seo_title: 'Custom Architecture Checks on the Python Import Graph'
description: >-
  Write your own architecture checks in plain Python against the import graph, and run them everywhere built-in archetype rules run.
---

# Writing custom checks

When no built-in check fits, write your own. A custom check is a normal `@rule` function that reads the project through `current_project()` and returns what it finds. It works everywhere built-in rules work: `archetype check`, pytest, `archetype.run()`, baselines, `@warn`, `@since`, `@escalate`, groups and `archetype.toml` policies.

## The contract

A check returns a list of `Violation` objects. An empty list, or returning nothing, means it passed. Anything else is reported as a rule error, including `return False`, a list of strings, `yield` and `async def`:

```python title="architecture.py"
from archetype import Violation, current_project, rule


@rule("services-import-at-most-five-modules")
def services_have_small_fan_out() -> list[Violation]:
    project = current_project()
    violations = []
    for module in project.modules("myapp.services"):
        imported = project.imports_of(module)
        if len(imported) > 5:
            violations.append(
                Violation(
                    module=module,
                    file=project.module_file(module),
                    line=0,  # about the whole file, not one import
                    message=f"imports {len(imported)} modules (limit 5).",
                )
            )
    return violations
```

To stop early, or to add context lines above the violations in reports, call `fail()` instead of returning. It raises `ArchitectureViolation`, which is what the built-in rules raise too:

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

`ArchitectureViolation` subclasses `AssertionError`, so a plain `assert` inside a rule also fails it. Any other exception is reported as a [rule error](faq.md#a-rule-reports-rule-error).

What `current_project()` gives you:

| Call | Returns |
|---|---|
| `project.modules("myapp.api")` | Module names matching a [pattern](concepts.md#module-patterns) |
| `project.imports_of(module)` | Modules it imports directly |
| `project.importers_of(module)` | Modules that import it directly |
| `project.import_location(source, target)` | `(file, line)` of the import statement |
| `project.import_sites(source, target)` | Every import statement behind an edge, with its [kind](concepts.md#import-kinds). `target` can also be an external module |
| `project.external_imports_of(module)` | Standard library and third-party modules it imports, as written (`sqlalchemy.orm`) |
| `project.module_file(module)` | The file defining the module, or `None` |
| `project.graph` | The full `networkx.DiGraph`; each edge has `file` and `line` |

The graph's nodes are your project's own modules only. Imports of the standard library and third-party packages are listed by `project.external_imports_of()`, as in [banning a third-party package](#ban-a-third-party-package-from-a-layer) below.

## Make the report readable

- **Give every violation a real location.** For a violation about one import, use `project.import_location(source, target)`. For a violation about a whole file, use `file=project.module_file(module)` and `line=0`: reports show the file without a line number. Reports, baselines, SARIF and GitHub annotations all use the location.
- **Set `target` for a violation about one import.** Pass the imported module, as in `Violation(..., target=imported)`. The text report then reads `imports <target>` under the location, and JSON and SARIF include it, like the built-in rules.
- **Otherwise, write the message as what's wrong.** Without a `target`, the text report shows your message under the location, such as `imports requests, an I/O library.`
- **Set `fingerprint` when the location and message can change but the finding doesn't.** A [baseline](concepts.md#baselines) then matches the violation by rule and fingerprint alone. `no_cycles()` uses it for each group of modules that import each other: the group's sorted modules, as in `fingerprint=", ".join(sorted(modules))`. Leave it unset otherwise: the module, target, file and message already identify most findings.

## Cookbook

Each recipe below was run against a small sample project. The output shown is real.

### Ban a third-party package from a layer

Keep the domain layer free of I/O libraries. For a plain ban, the built-in check is enough: `imports("myapp.domain").must_not_import("requests")` (see [third-party packages](rules.md#third-party-and-standard-library-packages)). A custom check lets you write your own message, here for a whole list of packages at once:

```python
from archetype import Violation, current_project, rule


@rule("domain-has-no-io-libraries")
def domain_has_no_io_libraries() -> list[Violation]:
    banned = {"requests", "httpx", "sqlalchemy", "boto3"}
    project = current_project()
    violations = []
    for module in project.modules("myapp.domain"):
        for imported in project.external_imports_of(module):
            package = imported.split(".")[0]
            if package in banned:
                for site in project.import_sites(module, imported):
                    violations.append(
                        Violation(
                            module=module,
                            file=site.file,
                            line=site.line,
                            message=f"imports {package}, an I/O library.",
                        )
                    )
    return violations
```

```text
  ✗ domain-has-no-io-libraries
    - myapp/domain/order.py:2
        imports requests, an I/O library.
    - myapp/domain/order.py:3
        imports sqlalchemy, an I/O library.
```

### Keep modules small

```python
@rule("modules-stay-under-400-lines")
def modules_stay_under_400_lines() -> list[Violation]:
    project = current_project()
    violations = []
    for module in project.modules("myapp"):
        path = project.module_file(module)
        if path is None:
            continue
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines > 400:
            violations.append(
                Violation(module=module, file=path, line=0, message=f"{lines} lines (limit 400).")
            )
    return violations
```

```text
  ✗ modules-stay-under-400-lines
    - myapp/api/big.py
        420 lines (limit 400).
```

### No private names across packages

A leading underscore means "internal". Fail when one package imports another package's underscored names:

```python
@rule("no-private-imports-across-packages")
def no_private_imports_across_packages() -> list[Violation]:
    project = current_project()
    violations = []
    for module in project.modules("myapp"):
        path = project.module_file(module)
        if path is None:
            continue
        own_package = module.split(".")[:2]  # e.g. ["myapp", "billing"]
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
                continue
            if node.module.split(".")[:2] == own_package:
                continue
            for alias in node.names:
                if alias.name.startswith("_"):
                    violations.append(
                        Violation(
                            module=module,
                            file=path,
                            line=node.lineno,
                            message=f"imports private name '{alias.name}' from another package.",
                        )
                    )
    return violations
```

```text
  ✗ no-private-imports-across-packages
    - myapp/api/routes.py:1
        imports private name '_round_total' from another package.
```

### No cycles between packages

`no_cycles()` finds cycles between modules. Two packages can still depend on each other without any module-level cycle: `blue.b` imports `green.g`, and `green.g` imports `blue.b2`. This check rolls imports up to the direct children of a package and looks for cycles between them:

```python
import networkx as nx


@rule("no-cycles-between-packages")
def no_cycles_between_packages() -> list[Violation]:
    project = current_project()
    parent = "myapp"
    depth = parent.count(".") + 2

    def child(name: str) -> str:
        return ".".join(name.split(".")[:depth])

    packages = nx.DiGraph()
    for source, target in project.graph.edges:
        if not (source.startswith(parent + ".") and target.startswith(parent + ".")):
            continue
        a, b = child(source), child(target)
        if a != b and not packages.has_edge(a, b):
            packages.add_edge(a, b, example=(source, target))

    violations = []
    for component in nx.strongly_connected_components(packages):
        if len(component) < 2:
            continue
        for a, b in packages.subgraph(component).edges:
            source, target = packages.edges[a, b]["example"]
            file, line = project.import_location(source, target)
            violations.append(
                Violation(
                    module=source,
                    file=file,
                    line=line,
                    message=f"{a} and {b} depend on each other ({source} imports {target}).",
                )
            )
    return violations
```

```text
  ✗ no-cycles-between-packages
    - myapp/blue/b.py:1
        myapp.blue and myapp.green depend on each other (myapp.blue.b imports myapp.green.g).
    - myapp/green/g.py:1
        myapp.green and myapp.blue depend on each other (myapp.green.g imports myapp.blue.b2).
```

`networkx` is installed with archetype, because the import graph is built on it.

## Before writing a check, look for a built-in one

Several common limits are built in:

| Need | Built-in |
|---|---|
| Limit how many modules a module imports, or is imported by | `imports(src).fan_out_at_most(n)` / `fan_in_at_most(n)` |
| Limit how deep imports reach | `imports(src).max_depth(n)` |
| Class naming conventions | `classes_in(pattern).all_match(regex)` |
| A required function in every module | `functions_in(pattern).must_include(name)` |
| Only import through `__all__` | `public_api(package).enforce()` |

See [Writing rules](rules.md#all-checks) for the full list.

## Share checks between projects

A custom check is ordinary Python, so it can live in a package and be reused across repositories with `use()`. See [Shared, inheritable rule packs](rules.md#shared-inheritable-rule-packs).

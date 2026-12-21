---
seo_title: 'Writing Architecture Rules in Python | archetype'
description: >-
  Every architecture check in archetype: forbidden imports, layers, independent packages, import cycles, public APIs, naming rules and deprecations.
---

# Writing rules

Rules live in `architecture.py` at your project root. A rule is a plain Python function registered with `@rule("name")`; inside it, you call one or more checks. A rule passes when its checks find nothing, and fails with every violation they found.

```python
from archetype import imports, rule

@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("myapp.api").must_not_import("myapp.db")
```

## Module patterns

Every check selects modules with a dotted pattern. [How archetype works](concepts.md) explains how module names and the import graph are built.

| Pattern | Matches |
|---|---|
| `myapp.api` | `myapp.api` and everything beneath it (`myapp.api.routes`, `myapp.api.v1.users`, ...) |
| `myapp.*` | Each direct child of `myapp`, without its submodules (`*` matches within one segment) |
| `myapp.**.models` | A `models` module at any depth under `myapp` (`**` matches any number of segments) |
| `**` | Every module in the project |

Patterns use module names, not file paths: `myapp.api`, not `src/myapp/api.py`. A target can also be a standard library or third-party package, such as `sqlalchemy` or `django.db`. See [third-party and standard library packages](#third-party-and-standard-library-packages).

## All checks

| Check | Fails when |
|---|---|
| `imports(src).must_not_import(target)` | A module in `src` directly imports a module in `target`. |
| `imports(src).must_not_depend_on(target)` | A module in `src` reaches `target` through any chain of imports, including the packages whose `__init__.py` runs. The JSON message shows the full path, e.g. `myapp.api.users → myapp.services.auth → myapp.db.session`. |
| `imports(src).must_only_import_from(*allowed)` | A module in `src` imports one of your modules outside the `allowed` patterns. With `allow_external=[...]`, also a standard library or third-party package outside that list. |
| `imports(src).has_no_cycles()` / `no_cycles(pattern)` | The selected modules import each other in a loop. `no_cycles()` reports each group of modules that import each other once, with the imports to remove; see [import cycles](#import-cycles). `no_cycles(pattern, allow_init_cycles=True)` allows a package and its own submodule importing each other. See [package init cycles](#package-init-cycles). |
| `imports(src).max_depth(n)` | An import reaches more than `n` dotted segments deep. See [depth and coupling](#import-depth-and-coupling-limits). |
| `imports(src).fan_in_at_most(n)` / `fan_out_at_most(n)` | A module is imported by, or imports, more than `n` modules. |
| `layers([...]).are_ordered()` | A lower layer imports a higher one. With `indirect=True`, also through modules outside the layers. See [strict layering](#strict-layering-no-skipping) and [indirect imports](#indirect-imports). |
| `layers([...]).are_adjacent()` | Any cross-layer import other than to the layer directly below. |
| `independent([...])` | Two of the listed packages import each other. With `indirect=True`, also through modules outside the packages. See [independent packages](#independent-packages). |
| `module(protected).only_imported_within(parent, ...)` | `protected` is imported from outside `parent`. Pass several parents to allow importers from each. Imports inside the protected package itself are always allowed. |
| `public_api(package).enforce()` | An import reaches past the package's `__all__` into its internals. See [public API enforcement](#public-api-enforcement). |
| `deprecated(pattern, sunset=..., reason=...)` | The module is imported from anywhere outside itself. See [deprecating a module](#deprecating-a-module). |
| `classes_in(pattern).all_match(regex)` | A class in the matched modules has a name that doesn't fully match `regex`. |
| `functions_in(pattern).must_include(name)` | A matched module doesn't define a top-level function called `name`. |

`imports` is importable from `archetype`; everything else comes from `archetype.rules`.

A few of these in practice:

```python
from archetype import imports, rule
from archetype.rules import classes_in, functions_in, module

@rule("domain-stays-pure")
def domain_stays_pure() -> None:
    # The domain layer may only use itself and shared core code.
    imports("myapp.domain").must_only_import_from("myapp.domain", "myapp.core")

@rule("api-never-reaches-db")
def api_never_reaches_db() -> None:
    # Not even indirectly, through a service that leaks a session.
    imports("myapp.api").must_not_depend_on("myapp.db")

@rule("core-internals-are-private")
def core_internals_are_private() -> None:
    module("myapp.core.internal").only_imported_within("myapp.core")

@rule("services-are-named-services")
def services_are_named_services() -> None:
    classes_in("myapp.services").all_match(r"[A-Z]\w*Service")

@rule("migrations-define-upgrade")
def migrations_define_upgrade() -> None:
    functions_in("myapp.migrations.*").must_include("upgrade")
```

If a pattern matches no modules, the rule is reported as a warning with suggestions instead of silently passing. See [diagnostics](usage.md#diagnostics).

## What failures look like

Each check below is shown failing on a tiny project, with the output `archetype check .` prints. Seeing the shape of a violation is the quickest way to tell a real problem from a rule pointed at the wrong modules.

The snippets show only the rule body: `imports`, `module` and `rule` come from `archetype`, and `classes_in`, `functions_in` and `no_cycles` from `archetype.rules`.

### `must_not_depend_on`

`myapp/api/routes.py` imports `myapp.services.auth`, which imports `myapp.db.session`, so the API reaches the database without naming it:

```python
@rule("api-never-reaches-db")
def api_never_reaches_db() -> None:
    imports("myapp.api").must_not_depend_on("myapp.db")
```

```text
General
=======
  ✗ api-never-reaches-db
    - myapp/api/routes.py:1
        myapp.api.routes → myapp.services.auth → myapp.db
    - myapp/api/routes.py:1
        myapp.api.routes → myapp.services.auth → myapp.db.session
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

Both the package and the module it reaches are reported, and the file and line point at the import that starts the chain.

### `must_only_import_from`

`myapp/domain/order.py` imports `myapp.infra.repo`:

```python
@rule("domain-stays-pure")
def domain_stays_pure() -> None:
    imports("myapp.domain").must_only_import_from("myapp.domain")
```

```text
General
=======
  ✗ domain-stays-pure
    Allowed imports for 'myapp.domain': myapp.domain.
    - myapp/domain/order.py:1
        imports myapp.infra.repo
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

The line above the violation repeats the allowed patterns, so a rule with several of them is easy to check against the import that was reported.

### `only_imported_within`

`myapp/api/routes.py` imports a module that belongs to `myapp.core`:

```python
@rule("core-internals-are-private")
def core_internals_are_private() -> None:
    module("myapp.core.internal").only_imported_within("myapp.core")
```

```text
General
=======
  ✗ core-internals-are-private
    - myapp/api/routes.py:1
        imports myapp.core.internal
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

The violation is reported at the import that breaks the rule, not at the protected module, because that is the line to change.

### `classes_in`

`myapp/services/payment.py` defines `PaymentHelper`:

```python
@rule("services-are-named-services")
def services_are_named_services() -> None:
    classes_in("myapp.services").all_match(r"[A-Z]\w*Service")
```

```text
General
=======
  ✗ services-are-named-services
    - myapp/services/payment.py
        Class 'PaymentHelper' does not match required pattern '[A-Z]\w*Service'.
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

Naming violations carry no line, because a class is found by parsing the file rather than by following an import.

### `functions_in`

`myapp/migrations/001_add_users.py` defines `apply()` but no `upgrade()`:

```python
@rule("migrations-define-upgrade")
def migrations_define_upgrade() -> None:
    functions_in("myapp.migrations.*").must_include("upgrade")
```

```text
General
=======
  ✗ migrations-define-upgrade
    - myapp/migrations/001_add_users.py
        Missing required top-level function 'upgrade'.
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

A module that the pattern matches and that defines nothing at all is reported the same way.

### `no_cycles`

`myapp/a.py` and `myapp/b.py` import each other:

```python
@rule("no-cycles")
def no_import_cycles() -> None:
    no_cycles("myapp")
```

```text
General
=======
  ✗ no-cycles
    2 modules import each other: myapp.a, myapp.b.
    One way to break every cycle in this group is to remove this import: myapp/b.py:1 (myapp.b imports myapp.a).
    - myapp/a.py:1
        myapp.a → myapp.b → myapp.a
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

The two lines above the chain list the modules in the group and the imports that would break it: remove those and the group is acyclic. The chain starts and ends at the same module, and the file and line point at the first import in it. A heavily tangled graph reports one short chain per group of modules instead of every cycle; see [package init cycles](#package-init-cycles).

## Third-party and standard library packages

Keep a framework out of the domain layer by naming the package as the target:

```python
@rule("domain-is-framework-free")
def domain_is_framework_free() -> None:
    imports("myapp.domain").must_not_import("sqlalchemy")
    imports("myapp.domain").must_not_import("django")
```

`must_not_import()` reports `from sqlalchemy.orm import Session` in `myapp/domain/order.py`, because `sqlalchemy` matches `sqlalchemy.orm` the same way `myapp.api` matches `myapp.api.routes`. To also catch the domain reaching the framework through another of your modules, use `must_not_depend_on()`:

```python
imports("myapp.domain").must_not_depend_on("sqlalchemy")
# myapp.domain.order → myapp.infra.repository → sqlalchemy.orm
```

The chain ends at the first of your modules that imports the package. Imports inside third-party packages are not followed.

To list everything a layer may use instead, give `must_only_import_from()` an `allow_external` list. `"stdlib"` stands for the whole standard library of the Python running archetype:

```python
imports("myapp.domain").must_only_import_from(
    "myapp.domain",
    "myapp.core",
    allow_external=["stdlib", "pydantic"],
)
```

Without `allow_external`, `must_only_import_from()` only checks imports of your own modules, as before. `allow_external=[]` allows no external import at all.

A module counts as external when its top-level package isn't one of your project's. These checks see external imports; `has_no_cycles()`, `no_cycles()`, `layers()`, `independent()`, `max_depth()`, `fan_in_at_most()`, `fan_out_at_most()` and `archetype graph` don't, so they work as before.

A forbidden package that nothing imports is the clean case, so it gets no "matched 0 modules" warning when it's in the standard library, installed, or imported elsewhere in the project. A misspelled name such as `sqlalchmy` that matches nothing still gets the warning, with suggestions.

## Rule helpers

Rules are plain Python functions registered with decorators.

| Helper | Purpose | Example |
|---|---|---|
| `@rule("name")` | Register a rule with a display name. | `@rule("api-not-db")` |
| `@rule("name", timeout=seconds)` | Fail the rule if it runs longer than `timeout` seconds. Useful for slow custom checks. | `@rule("fan-out", timeout=10)` |
| `@warn` | Report violations without failing the exit code. | `@warn` |
| `@skip` / `@skip(reason="...")` | Temporarily skip a rule. | `@skip(reason="Refactor in progress")` |
| `@since("YYYY-MM-DD")` | Only report violations in files modified after a date. | `@since("2026-01-01")` |
| `@escalate(warn_until="YYYY-MM-DD")` | Warning-only through the date, then a hard failure automatically. | `@escalate(warn_until="2027-06-30")` |
| `group("name")` | Assign enclosed rules to a group. | `with group("Layer boundaries"):` |
| `use(module)` | Register the rules defined in another module or package, or made by a [preset](presets.md). | `use(acme_archetype_rules)` |

A rule that times out is reported as failed, and the run moves on. The built-in rules and the `imports()` DSL then stop at their next step through the graph. Python can't stop other code from outside, so a loop or a slow call you wrote yourself inside the rule keeps running in the background until it finishes.

Decorator order tip: write `@rule(...)` as the top decorator, above wrappers such as `@warn`, `@skip`, `@since`, or `@escalate`.

```python
@rule("warning-example")
@warn
def warning_example() -> None:
    ...
```

## Inferring rules from your code

`archetype init --infer` reads your import graph and writes an `architecture.py` describing the architecture you already have:

```text
$ archetype init . --infer

Analyzed shop: 25 modules, 22 internal imports, 8 top-level components.

  Layers          api → services → repositories → db → core
  Independent     billing, orders, shipping
  Protected       core.internal (already leaking)
  Cycles          found in 2 places (added as a warning)
  Possible leaks  db → api (1×)

Wrote ./architecture.py: 5 rules, no failures today, 3 warnings pointing at problems that already exist.
Run archetype check . to see them.
```

It looks at the top-level packages inside your project (`shop.api`, `shop.billing`, ...) and how they import each other, then proposes:

| Rule | Inferred from |
|---|---|
| `layers([...]).are_ordered()` | The longest chain of packages where each imports the next and nothing imports back up. |
| `independent([...])` | Packages that use other packages but never reach each other, directly or indirectly. Typically feature packages like `billing` / `orders` / `shipping`. |
| `module(...).only_imported_within(...)` | `internal` and `_private` subpackages that are only imported from inside their parent. |
| `no_cycles(...)` | Always added. It becomes a `@warn` rule when import cycles already exist. |
| `imports(...).must_not_import(...)` (`@warn`) | Possible leaks: a rare import that runs against the rest of the code and closes a loop, like a single `db → api` import next to many `api → … → db` imports. See [Possible leaks](#possible-leaks) for what is reported and what is set aside. |

Every generated rule runs through the rule engine before the file is written. Rules that hold today are enforced. Rules that describe a problem that already exists are marked `@warn`, so they are reported but never fail the run. Fix the problem, then delete the `@warn` line. When an upward import breaks the full layering, you get two layer rules: an enforced one that leaves out the layer the leak reaches into, and a `@warn` one for the full stack.

The generated file is commented with the evidence for each rule (import counts, file and line of each leak, example cycles), so you can review it before committing:

```python
with group("Independence"):
    # These packages never import each other today, directly or indirectly.
    # Keep them decoupled: share code through a lower layer instead.
    @rule("independent-packages")
    def independent_packages() -> None:
        independent(
            [
                "shop.billing",
                "shop.orders",
                "shop.shipping",
            ]
        )
```

Useful to know:

- `--dry-run` prints the generated file instead of writing it.
- Tests, docs, examples, benchmarks and scripts are left out of inference. Exclusions from `archetype.toml` apply too.
- Modules that import the root package itself (`import myapp`) hide what they actually use. Those packages are left out of independence rules, and the summary tells you how many there are.
- Packages that import each other heavily in both directions cannot be layered. They are listed as *tangled* rather than guessed at.

### Possible leaks

A loop between packages can be broken in several places, and the rarest import in it is not necessarily the mistake. A CLI package that imports each feature it runs once, while the features import the CLI's exception classes, has the rare import going the right way. So an import is reported as a possible leak, with a `@warn` rule, only when the evidence points at it:

- **At least one of its imports runs when the module loads.** An import inside a function is a deliberate choice, usually made to break that very loop.
- **It does not come mostly from a module that wires the program together.** Entry points (`urls`, `wsgi`, `asgi`, `settings`, `main`, `__main__`, `cli`, `manage`, `bootstrap`, anything in a `commands` package) and modules that import most of the packages in their loop (a GraphQL schema or a search registry that gathers every app) import "upward" by design.
- **The packages it points at reach back to its package on their own.** They do so without any other rare import, through a route that clearly outweighs it: either the route's weakest link involves at least three times as many modules on each side, or the route is a chain of at least three imports between packages. Breadth is counted in modules, not imports, so four modules that all import one `exceptions` module count as a narrow dependency.
- **The opposite direction does not qualify too.** If it does, the evidence cannot tell which way the packages are meant to depend, and neither is reported.

The rest are set aside, and the summary says how many. Each possible leak is still a judgment call, which the generated comment says: it may be an accident, or a deliberate shortcut. Check before fixing. The layer rules are not affected: an upward import inside the layer order still produces the `@warn` rule for the full stack, whether or not it is reported as a possible leak.

## Public API enforcement

`module(...).only_imported_within(...)` protects a module by name. `public_api(...)` protects it by declared interface: a package states what it exposes with `__all__`, and any import that reaches past that — straight into an internal submodule — is a violation, regardless of which module is doing the reaching.

```python
# billing/__init__.py
from .invoice import Invoice

__all__ = ["Invoice"]
```

```python
from archetype import rule
from archetype.rules import public_api

@rule("billing-public-interface")
def billing_public_interface() -> None:
    public_api("billing").enforce()
```

```python
from billing import Invoice          # OK: goes through the declared interface
from billing.invoice import Invoice  # Violation: reaches past it into billing.invoice
```

A submodule can be declared public in its own right by naming it in `__all__` (`__all__ = ["Invoice", "reporting"]` allows `import billing.reporting` and everything beneath it). `public_api(...)` requires the target package to declare `__all__` as a literal list or tuple of strings in its `__init__.py`; it raises a clear error naming the file if `__all__` is missing, computed, or the package has no `__init__.py` (namespace packages are not supported, since there is nowhere to declare an interface). A pattern can also match several packages at once, e.g. `public_api("myapp.*")` to enforce every top-level package's interface in one rule.

## Strict layering: no skipping

`layers([...]).are_ordered()` stops a lower layer from importing an upper one, but still allows a top layer to reach straight past a middle layer into the bottom one. `are_adjacent()` closes that gap: every cross-layer import must go through the layer directly below it.

```python
from archetype import rule
from archetype.rules import layers

@rule("layers-are-strict")
def layers_are_strict() -> None:
    layers(["myapp.api", "myapp.services", "myapp.db"]).are_adjacent()
```

```python
# myapp/api.py
from myapp import services  # OK: the adjacent layer
from myapp import db        # Violation: skips over services
```

`are_adjacent()` is a strict superset of `are_ordered()` — it also catches upward imports — so call one or the other for a given layer list, not both, to avoid the same edge being reported twice.

## Independent packages

Layers describe *vertical* structure. `independent([...])` describes *horizontal* structure: sibling packages that must not import each other, and share code only through a lower layer.

```python
from archetype import rule
from archetype.rules import independent

@rule("features-are-independent")
def features_are_independent() -> None:
    independent(["myapp.billing", "myapp.orders", "myapp.shipping"])
```

```python
# myapp/orders/cart.py
from myapp.core import money       # OK: a shared lower layer
from myapp.billing import invoices  # Violation: orders imports billing
```

Imports within a single package are allowed. Every cross-package import is reported, not just the first one.

## Indirect imports

`layers(...).are_ordered()` and `independent(...)` check direct imports. A lower layer can still reach an upper one through a module that belongs to no layer, and two independent packages can meet through a shared helper:

```python
# myapp/db/store.py
from myapp.utils import helper   # helper is in no layer

# myapp/utils/helper.py
from myapp.api import views      # so db reaches api through utils
```

Pass `indirect=True` to report these chains too:

```python
@rule("layers-point-down")
def layers_point_down() -> None:
    layers(["myapp.api", "myapp.services", "myapp.db"]).are_ordered(indirect=True)


@rule("features-are-independent")
def features_are_independent() -> None:
    independent(["myapp.billing", "myapp.orders"], indirect=True)
```

Each chain is reported once, at its first import, with the full path:

```text
  ✗ layers-point-down
    - myapp/db/store.py:1
        myapp.db.store → myapp.utils.helper → myapp.api.views
```

Only chains through modules outside the listed layers or packages are added. A chain through a listed module is already reported as that module's own direct import. For one pair of modules, `imports(src).must_not_depend_on(target)` follows every chain, whatever it passes through.

These chains also follow package initializers. Importing a submodule runs the `__init__.py` of every package above it, so `import myapp.db.session` depends on `myapp.db` and on whatever `myapp/db/__init__.py` imports. A rule on `myapp.db.connection` reports `myapp.api.users → myapp.db → myapp.db.connection` for that import, even though the file writes only `import myapp.db.session`.

`must_not_import()` still reports only the imports written in the code, and the graph itself is unchanged. A module does not inherit the initializer of its own package: what `myapp/db/__init__.py` imports is not a dependency of `myapp.db.session`.

## Allowing specific imports

Sometimes one import breaks a rule for a good reason. A health-check endpoint has to ping the database, even though the API layer must not import it. Instead of dropping the rule, list that import in `allow=`, with the reason:

```python
from archetype import Allow, imports, rule


@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("myapp.api").must_not_import(
        "myapp.db",
        allow=[
            Allow("myapp.api.health", "myapp.db.ping", reason="liveness probe needs the database"),
        ],
    )
```

`myapp.api.health` may now import `myapp.db.ping`. Every other import from `myapp.api` into `myapp.db` still fails.

- **Patterns.** `source` and `target` are module patterns like everywhere else: `Allow("myapp.api.**", "myapp.db", reason=...)` lets any module under `myapp.api` import `myapp.db` or its submodules. `target` can also name a third-party or standard library module.
- **A reason is required.** `Allow(source, target)` without `reason=` raises an error, so every exception explains itself in code review.
- **Allowed imports stay visible.** Reports list them under the rule, with the reason. JSON reports have them in each rule's `allowed` list, and SARIF marks them as suppressed results, see [report formats](reports.md).
- **Stale exceptions are reported.** When an `Allow` no longer matches any import the rule would report, because the code changed, the rule warns:

  ```text
  ⚠ api-must-not-import-db
      Stale exception: Allow('myapp.api.health', 'myapp.db.ping') matches no import this rule reports. Remove it.
  ```

  With `--strict` (or `strict = true`), that warning fails the run, so dead exceptions cannot pile up.

`allow=` works on every check that reports imports: `must_not_import()`, `must_not_depend_on()`, `must_only_import_from()`, `max_depth()`, `module(...).only_imported_within()`, `layers(...).are_ordered()`, `layers(...).are_adjacent()` and `independent()`.

For checks that follow chains of imports (`must_not_depend_on()`, and `indirect=True`), an allowed import is left out of the search: no reported chain passes through it. Another chain to the same target is still reported. Allowing `myapp.db.ping` also covers running `myapp/db/__init__.py`, which importing it implies.

Cycle checks do not take `allow=`; for the Flask-style package cycle, see [package init cycles](#package-init-cycles).

**`Allow` or a baseline?** A [baseline](concepts.md#baselines) freezes debt you plan to fix, in a generated file. `Allow` records a decision that an import is fine, next to the rule it bends, with the reason.

## Import cycles

`no_cycles(pattern)` reports each group of modules that import each other in a loop as one violation. In graph terms, a group is a strongly connected component: every module in it can reach every other one through imports. One tangle can contain hundreds of cycles, but they all go away the same way, by removing imports inside the group, so the group is what the report shows:

```text
  ✗ no-cycles
    3 modules import each other: myapp.billing, myapp.orders, myapp.shipping.
    One way to break every cycle in this group is to remove these 2 imports: myapp/orders.py:1 (myapp.orders imports myapp.billing); myapp/shipping.py:1 (myapp.shipping imports myapp.orders).
    - myapp/orders.py:1
        myapp.orders → myapp.billing → myapp.orders
```

- **The modules of the group.** Up to five are named. In a larger group the most connected ones come first, since most of the cycles run through them.
- **Imports to remove.** Removing them breaks every cycle in the group, and none of them is redundant: keep any one of them while removing the rest, and a cycle stays. It's one way to do it, not the only one: you can often keep one of these imports by removing others instead. Finding the smallest possible set is too slow on a large group, so it isn't always the smallest. Up to eight imports are named, and the rest are counted.
- **One cycle as an example**, starting at the group's most connected module.

A [baseline](concepts.md#baselines) records a group by its modules. The group stays suppressed while imports inside it change, and shows up as new when a module joins it, because then the tangle has grown. With `--changed-from`, a group is reported when any file in it changed.

To list every cycle as its own violation instead, pass `report="cycles"`:

```python
@rule("no-cycles")
def no_import_cycles() -> None:
    no_cycles("myapp", report="cycles")
```

Each cycle is then one violation, and a baseline records each cycle separately. The group lines are still shown above the cycles. Listing stops after 1,000 cycles, since a heavily tangled package can have millions: above that, the report shows one violation per group, as without `report="cycles"`.

## Package init cycles

Some layouts make a package's `__init__.py` and one of its own submodules import each other on purpose. Flask blueprints are the common case:

```python
# myapp/blog/__init__.py
from flask import Blueprint

bp = Blueprint("blog", __name__)

from myapp.blog import views  # registers the routes on bp

# myapp/blog/views.py
from myapp.blog import bp
```

`no_cycles("myapp")` reports that as a cycle. To allow it, pass `allow_init_cycles=True`:

```python
@rule("no-cycles")
def no_import_cycles() -> None:
    no_cycles("myapp", allow_init_cycles=True)
```

Only cycles of exactly two modules, a package and one of its own submodules, are allowed. Longer cycles are still reported, such as a blueprint importing the app factory that registers it (`myapp → myapp.blog → myapp.blog.views → myapp`).

## Import depth and coupling limits

Three checks on `imports(...)` catch structural drift that shows up gradually, rather than one specific forbidden import:

| Check | Flags | Example |
|---|---|---|
| `max_depth(n)` | Any import reaching more than `n` dotted segments deep | `imports("**").max_depth(3)` |
| `fan_in_at_most(n)` | A matched module imported by more than `n` other modules | `imports("myapp.core.*").fan_in_at_most(15)` |
| `fan_out_at_most(n)` | A matched module importing more than `n` other modules | `imports("myapp.*").fan_out_at_most(10)` |

```python
from archetype import imports, rule

@rule("no-deep-reaches")
def no_deep_reaches() -> None:
    imports("myapp").max_depth(4)

@rule("core-utils-not-overloaded")
def core_utils_not_overloaded() -> None:
    # A low-level utility with too many importers is a hidden hub; catch
    # it before "just add one more caller" becomes a refactor no one can do.
    imports("myapp.core.utils").fan_in_at_most(20)

@rule("handlers-not-doing-too-much")
def handlers_not_doing_too_much() -> None:
    # A module that imports too much is usually a module doing too much.
    imports("myapp.api.*").fan_out_at_most(8)
```

Fan-in and fan-out violations point at the module's own defining file, since the violation is about its overall shape rather than one specific import line.

## Deprecating a module

`deprecated(pattern, sunset=..., reason=...)` flags every import of a module or package from outside itself, with a message that names the reason and counts down to (or past) the sunset date — self-imports within the deprecated subtree, such as its own `__init__.py` re-exporting a sibling submodule, are not flagged.

```python
from archetype import rule
from archetype.rules import deprecated

@rule("legacy-billing-removed")
def legacy_billing_removed() -> None:
    deprecated(
        "myapp.legacy_billing",
        sunset="2027-06-30",
        reason="replaced by myapp.billing_v2",
    )
```

```
Deprecated module import: 'myapp.reports' imports 'myapp.legacy_billing', which
is deprecated (replaced by myapp.billing_v2). Scheduled for removal on
2027-06-30 (250 day(s) remaining).
```

`deprecated(...)` always reports a violation when the module is imported — it does not decide pass/fail from the date itself, keeping severity policy in one place. Combine it with [`@escalate`](#gradual-severity-escalation) to make it warn now and start failing the build exactly on `sunset`, with no second step to remember on the day:

```python
@rule("legacy-billing-removed")
@escalate(warn_until="2027-06-30")
def legacy_billing_removed() -> None:
    deprecated("myapp.legacy_billing", sunset="2027-06-30")
```

Both `sunset` and `reason` are optional; without `sunset` the message reports "No removal date is set."

## Gradual severity escalation

Rolling out a brand-new architecture rule org-wide as a hard failure on day
one blocks every pull request that happens to touch an existing violation
at once. `@escalate` schedules the transition instead: the rule is
warning-only up to a deadline, then becomes a hard failure automatically
from that date on, with no code or config change needed on the day itself.

```python
@rule("no-legacy-imports")
@escalate(warn_until="2027-06-30")
def no_legacy_imports() -> None:
    imports("myapp").must_not_import("myapp.legacy")
```

Through 2027-06-30 (inclusive), violations show up as warnings — visible
in output, but they don't fail the exit code, same as `@warn`. From
2027-07-01 onward, the same rule fails the build on any remaining
violation.

This differs from manually changing a rule's `archetype.toml` policy from
`"warning"` to `"error"` on the deadline: nobody has to remember to make
that edit, and every project depending on a [shared rule package](#shared-inheritable-rule-packs)
escalates on the same date without needing to coordinate the timing
themselves.

A rule currently in its warning period is shown with its deadline, for
example `no-legacy-imports (warn until 2027-06-30)`, and the deadline is
also included in JSON (`escalate_date`) and SARIF report output.

## Shared, inheritable rule packs

Publish a set of rules as a normal installable Python package so multiple
repositories can enforce the same policy without copy-pasting
`architecture.py` between them:

```python
# In the shared package (e.g. acme_archetype_rules)
from archetype import group, imports, rule

with group("Org baseline"):
    @rule("no-direct-db-access-from-api")
    def no_direct_db_access_from_api() -> None:
        imports("api").must_not_import("db")
```

```python
# In each consuming project's architecture.py
import acme_archetype_rules
from archetype import use

use(acme_archetype_rules)
```

`use()` registers every `@rule`-decorated function found in a module (or
accepts individual rule functions, or an iterable of them). Unlike a bare
`import`, it's safe to call even when the shared module was already
imported earlier in the same process — for example, a monorepo's pytest
plugin collecting multiple `architecture.py` files against the same shared
package — because Python only re-executes a module's `@rule` decorators
the first time it's imported.

A repository can still relax or disable one inherited rule locally without
touching the shared package, using the normal per-rule `policy` setting in
`archetype.toml`, matched by the rule's name:

```toml
[rules."no-direct-db-access-from-api"]
policy = "warning"
```

See [`examples/shared-rules/`](https://github.com/MossabArektout/archetype-py/tree/main/examples/shared-rules) for a complete,
runnable example.

# Changelog

## Unreleased

### Added
- Opt-in `archetype ai setup` and `archetype ai interview` (issue #150),
  available through the optional `archetype-py[ai]` extra (`httpx`). The API
  key is read from an environment variable and never stored, project files
  cannot configure the endpoint, and generated rules are checked against the
  real import graph before they are written.
- `archetype check` marks violations that come from an import inside a function
  with "(inside a function)", in the terminal and in pytest output (#213). For
  a chain or a cycle, the mark is about its first import.
- Violations have an `import_kind` in the JSON report and in Python:
  `runtime`, `lazy` (inside a function), `type_checking`, or `null` when the
  violation is not about one import. Existing baselines keep working.
- `ARCHETYPE_CACHE_DIR` sets where the import graph cache is kept (#129). Each
  project gets its own folder inside it, so projects can share one location.
- `archetype cache clear` deletes a project's cache (#129). It only deletes a
  folder that archetype created and that holds nothing else.

### Changed
- `archetype migrate import-linter` notes that archetype follows package
  `__init__.py` files above imported submodules when checking indirect imports.
- The page of `archetype graph --format html` has a new design. It opens with a
  diagram of the packages, each one above what it imports, with cycles marked.
  Click a package, then a module, to see what it imports and what imports it.
  A side panel lists the modules to start with and the packages that import each
  other. **All modules** shows a map of every module, where the ones imported
  the most are the largest. There is also a button for light and dark.
- `archetype migrate import-linter` writes one rule per `forbidden` contract
  (#245). It checks every source and target pair and collects all violations.
  After regenerating the file, select the contract with `--rule "<contract name>"`.
  Contracts that used to become several rules get a new rule name, so write
  existing baselines again with `--write-baseline`.

### Fixed
- Project template folders, whose name contains `{{` or `{%`, such as
  `{{ cookiecutter.repo_name }}`, are skipped (#255). Python can't import them,
  and a template file that isn't valid Python used to stop the whole run.
- `archetype check` keeps long violation file paths and line numbers on one
  line when text output is redirected to a file, pipe or CI log (#254).
- Archetype warns when files in several folders have the same module name, such
  as `common.x` in two services of a monorepo (#235). It treats them as one
  module, so it can report a cycle that is in neither service. The warning
  lists the names and suggests checking each service separately; it fails the
  run under `--strict`. Packages split across folders on purpose don't warn.
- `@since` filters old violations when combined with `@warn` or
  `@escalate`, regardless of decorator order (#243).
- `classes_in()`, `functions_in()`, and `public_api()` now suppress
  `SyntaxWarning` when parsing analyzed source files, sharing a thread-safe
  `parse_source()` helper with import-graph building (#236).
- Stacked `@warn`, `@since` and `@escalate` decorators preserve the registered
  rule name in reports and baselines (#242). Rewrite existing baselines that
  contain the Python function name instead of the name passed to `@rule`.
- Windows commands preserve literal `--exclude` patterns instead of expanding
  wildcards into filenames, for both `archetype` and `python -m archetype`
  (#246). Click no longer expands `~` or environment variables either; use
  shell-expanded or explicit paths when needed.
- GitHub annotations and SARIF locations now use the Git repository root
  for checks of subprojects, and CODEOWNERS matches against that same root
  (#244). JSON file paths remain relative to the checked project. A CODEOWNERS
  file inside a subproject is no longer used, only the repository's own, as on
  GitHub. This also works where git is missing or refuses to run, such as
  "dubious ownership" in a CI container.
- JSON and SARIF reports explain rule errors and timeouts. The JSON summary
  counts timed-out rules separately (#232).
- `fan_in_at_most()` now records importing files on its violations, so
  `--changed-from` reports fan-in violations caused by a changed importer
  (#234).
- `archetype add django-best-practices` also comments out
  `django-apps-do-not-reach-into-other-apps` when no app has a module it
  protects, such as `views` or `admin`. It showed as passing in projects
  without any Django app.
- `archetype init --infer` prints every warning `archetype check` prints about
  code it did not analyze: imports that did not resolve and modules that the
  `packages` setting leaves out, not only packages. It also names the
  top-level modules, such as `app.py`, that the inferred rules do not cover.
- Split packages no longer trigger false misrooted import warnings: every
  root of a split package is now checked, not just the first one found (#221).
- Suppress Python syntax warnings while building the import graph, without
  hiding actual syntax errors (#215).
- `must_not_depend_on()` builds the expanded dependency graph once per import
  graph instead of once per rule. The cache is rebuilt when the imports
  change, including when the counts stay the same.

## 0.8.1 - 2026-12-27

### Added
- `archetype graph --format html` draws a map that stays readable on large
  projects (#219). Modules are grouped by package, and packages sit above the
  ones they import. Every name has its normal size, so there is no zooming.
  - Pointing at a module shows what it imports and what imports it; clicking it
    lists both, with the file and line of each import.
  - "Show impact" lights up every module that a change to the selected one can
    affect, directly or through other modules, and shows the chain of imports
    behind each.
  - In the search box, Enter goes to the first match and then to the next one.
  - A side panel lists the imports that break a rule and the modules imported
    the most, a legend explains the arrows, and "Reset view" starts over.
  - With 100 imports or more, only the arrows that break a rule are drawn until
    you point at a module or choose "Show all arrows".

### Fixed
- `archetype add` comments out a template rule when the project has nothing
  for it to check, and lists it in its output (#217). Before, only the rule's
  patterns were commented out, so the rule stayed in `architecture.py`,
  checked nothing and showed as passing. `--keep-missing` still keeps every
  pattern and rule.
- Keep import count labels readable in HTML dependency graphs, including cycles (#218).
- `archetype init --infer` warns about packages it did not analyze, with the
  same message as `archetype check` (#216).

## 0.8.0 - 2026-12-22

### Added
- `no_cycles()` names, for each group of modules that import each other, a
  set of imports whose removal breaks every cycle in it, with the file and
  line of each (#197). None of them is redundant, but it is one way to break
  the cycles, not the only one, and not always the smallest. Up to eight are
  named and the rest counted.
- `no_cycles(pattern, report="cycles")` reports each cycle as its own
  violation, as before (#132).
- `Violation.fingerprint`: when set, a baseline matches the violation by rule
  and fingerprint alone, so its module, location and message can change.
  Baseline files store it in a `fingerprint` field.
- Architecture presets (#136). `archetype.presets` turns a common style into
  named rules with one call: `use(layered(["api", "services", "db"],
  root="myapp"))`. See the new "Architecture presets" page.
  - `layered(layers, root=...)`: layers point down (`adjacent=True` also
    forbids skipping a layer, `indirect=True` follows chains through other
    modules), and no import cycles under `root`.
  - `hexagonal(domain=..., application=..., adapters=...)`: dependencies
    point inward, the domain imports only itself, and optionally no listed
    framework (`forbid_external_in_domain=[...]`), ports that depend only on
    the domain (`ports=...`), and independent adapters.
  - `django_apps(root, shared=[...])`: apps never import one another except
    through shared code, which may be a whole app, a package elsewhere or one
    part of an app; shared code imports no app; no import cycles.
    `shared=["mysite.*.models"]` allows foreign keys across apps and keeps
    the rest of each app private.
  - Rules are named after the preset (`layered-layers-point-down`), so
    `--rule`, groups and `[rules]` policies in `archetype.toml` work on them.
    `name=` sets the prefix, so one project can use a preset twice.
  - Arguments are checked when `architecture.py` loads, and a mistake is
    reported with the argument's name.
- `archetype migrate import-linter` writes `architecture.py` from import-linter
  contracts (#134). It reads the file import-linter would read (`setup.cfg`,
  `.importlinter`, `pyproject.toml` or `importlinter.toml`), or the one given
  with `--config`; `--dry-run` prints the result.
  - `forbidden`, `layers` (with containers, optional layers and multi-module
    layers), `independence` and `protected` contracts become rules named after
    them. A contract that needs several checks becomes one rule per check, in a
    `group()` named after the contract, so every violation is reported.
  - `ignored_imports` and `allowed_imports` become `Allow` exceptions, each
    kept only on the rules that use it. An exception that allows more than the
    import-linter expression it came from is pointed out in a comment.
  - `acyclic_siblings`, `private_modules`, custom contract types, third-party
    packages in layers, independence and protected contracts, and options with
    no equivalent are kept as comments that say why.
  - The new rules run once, and the command reports which pass and which fail.
- "Coming from import-linter" and "Coming from Tach" were checked against
  import-linter 2.18 and Tach 0.35.3 by running the tools on the same
  projects. They now say what each tool supports fully, partly or not at all,
  and the README comparison table was corrected to match.
- `module(...).only_imported_within()` accepts several parents:
  `only_imported_within("myapp.api", "myapp.workers")` allows importers from
  either.
- Per-import exceptions (#128). Rules that report imports take
  `allow=[Allow(source, target, reason="...")]` to permit specific imports,
  documented next to the rule: `must_not_import()`, `must_not_depend_on()`,
  `must_only_import_from()`, `max_depth()`, `only_imported_within()`,
  `are_ordered()`, `are_adjacent()` and `independent()`.
  - `reason` is required, and `source` and `target` accept wildcards.
  - An exception that matches no import the rule reports is a warning
    ("stale exception, remove it"), so `--strict` fails on it.
  - Allowed imports are still listed: under the rule in text output, in a
    new per-rule `allowed` list in JSON (schema version unchanged), and as
    suppressed results with the reason as justification in SARIF.
  - Chain checks leave allowed imports out of the search, so no reported
    chain passes through one.
- `archetype add` installs curated rule sets into `architecture.py` (#36):
  `django-best-practices`, `fastapi-best-practices`, `flask-best-practices`,
  `celery-best-practices`, `layered-architecture`, `hexagonal-architecture`
  and `clean-architecture`. `archetype add --list` shows them and
  `archetype add <template> --info` explains each rule.
  - The rules are written for your package (detected, or `--package`), and
    patterns for modules the project doesn't have yet are commented out, so
    the first run has no "matched 0 modules" warnings.
  - The template goes in its own marked block at the end of the file. Rules
    already there are never changed; installing twice changes nothing,
    `--force` replaces only the template's block, and name clashes are
    refused.
  - After installing, the new rules run once and the command reports which
    pass and which fail on today's code.
- `archetype check --rule NAME` runs only the named rule. It can be repeated,
  and an unknown name exits `1` and lists the available rules. (#187)
- `[tool.archetype] packages = ["myapp"]` defines the packages that make up
  the project. When it is not set, the packages declared by hatch, setuptools,
  poetry or uv in `pyproject.toml` are used, then the top-level packages,
  namespace directories and modules. `archetype doctor` prints the resolved
  scope, including any top-level modules left out of it.
- Rules can target standard library and third-party packages (#127):
  - `imports("myapp.domain").must_not_import("sqlalchemy")` reports
    `from sqlalchemy.orm import Session` in the domain.
  - `must_not_depend_on("sqlalchemy")` also finds the package through your
    own modules: `myapp.domain.order → myapp.infra.repo → sqlalchemy.orm`.
  - `must_only_import_from(..., allow_external=["stdlib", "pydantic"])`
    lists the packages a layer may use. `"stdlib"` stands for the standard
    library. Without `allow_external`, external imports are not checked, as
    before.
  - `Project.external_imports_of(module)` lists them for custom checks, and
    `Project.import_sites()` accepts an external module as the target.
  - External imports are not graph nodes, so cycles, layers, fan-in/fan-out,
    `max_depth()` and `archetype graph` are unchanged. The cache is rebuilt
    once after upgrading.
- `examples/django/`: a runnable Django project with 14 rules for layered
  apps, a domain layer free of Django, and app boundaries, each explained in
  its README. The archetype test suite checks that every rule passes and
  catches the import it is meant to stop. (#72)
- `archetype check --strict` (or `strict = true` in the config file) exits
  `1` when any rule warns, including patterns that match no modules. Use it
  in CI so a typo'd pattern cannot pass silently. (#168)
- `archetype graph` can export part of a large graph and more formats (#135):
  - `--focus PATTERN` with `--depth N` exports one module's neighbourhood:
    what it imports and what imports it, `N` imports deep.
  - `--collapse-to N` merges modules into packages `N` names deep, with
    import counts on the edges.
  - `--highlight-violations` runs the rules in `architecture.py` and colours
    the imports that break them.
  - `--format dot` for Graphviz, and `--format html` for one page that works
    offline, with search, pan and zoom.
  - JSON edges have a `count`, and a `violation` flag with
    `--highlight-violations`.
- An unknown key in `[tool.archetype]` or `archetype.toml`, such as a typo,
  prints a warning that names the table and suggests the closest setting
  (`Did you mean 'workers'?`). Such keys used to be ignored silently. (#166)

### Fixed
- The pytest plugin runs rules the same way `archetype check` does. A rule
  that timed out or returned a failed `RuleResult`, and a `classes_in()` or
  `functions_in()` violation in a `src/` layout, used to pass under pytest.
  `architecture.py` can now also import a module beside it when pytest runs
  from another folder.
- `exclude` patterns are matched against paths relative to the project root
  in `src/` layouts too, as documented: `/src/myapp/legacy` used to have no
  effect. Patterns without a leading `/`, such as `myapp/legacy`, work as
  before; `/myapp/legacy` must now be written `/src/myapp/legacy`. The result
  no longer depends on whether pytest or the CLI built the cache.
- A rule that returns something other than violations is an error instead of
  a pass: `yield`, `async def`, `return False` or a list of strings.
- `classes_in()` and `functions_in()` check modules in `lib/` and nested
  `src/` folders. They used to match them, open no file, and pass.
- A project with no Python modules is an error in `archetype check`, pytest
  and `archetype.run()`. `archetype.run()` also raises `ValueError` for an
  unknown `group` or when there are no rules, instead of returning a passing
  report.
- `archetype check` warns when a package is not analyzed because modules are
  only read from a `src/` or `lib/` folder elsewhere in the repository. The
  warning fails the run under `--strict`; `doctor` lists the packages too.
- `@since` covers top-level modules beside `src/`.
- `archetype install-hook <folder>` works for a project below the repository
  root. It used to write the hook outside the repository, and the hook
  checked the repository root. Run it once per project in a monorepo; the
  hook checks all of them.
- `archetype check` no longer passes when it cannot see the project's own
  imports. Run from a repository root whose code lives in `backend/app` and
  imports itself as `app`, it used to resolve none of those imports and
  report every rule as passing. It now stops with an error that lists the
  imports it could not resolve, names the folder the code imports from, and
  says how to fix it. When only part of the project is affected (a vendored
  library, say), it is a warning, which fails the run under `--strict`.
  `init --infer`, `add` and `migrate` refuse in the same case instead of
  writing rules that check nothing, pytest reports a collection error, and
  `archetype.run()` raises `IncompleteAnalysisError`. `doctor` shows the
  count as `Unresolved own imports`.
- `archetype check` no longer edits the project's `.gitignore`. The cache is
  now a `.archetype_cache/` folder that ignores itself (its own `.gitignore`
  and a `CACHEDIR.TAG`), and `check` no longer leaves a `__pycache__` next to
  `architecture.py`. A cache file left by an older version is replaced.
- `archetype add` no longer picks the largest of several top-level packages
  when the project has several. On a Django project whose apps sit in the
  project folder (NetBox), the Django template was written for one app and
  treated its subpackages as apps, so the other apps went unchecked. It now
  lists the packages and asks for `--package`, explains when the packages
  are Django apps the template cannot cover, and warns when `--package`
  names a single Django app. A Django settings package (`config/`) next to
  the apps package no longer counts, and `packages` in `archetype.toml`
  settles the choice. `init` and `doctor` say when there are several.
- `init --infer` reports far fewer false "leaks". It used to flag the
  lightest import of every loop between packages as "most likely an
  accident", which on real projects often pointed the wrong way: Poetry's
  CLI calling its installer, Django's `apps` using `utils`, NetBox's URL
  configuration importing every app. An import is now reported as a
  possible leak only when the evidence holds: it is not only inside
  functions, it does not come mostly from an entry point or a module that
  wires packages together, the reverse route stands on its own and clearly
  outweighs it, and the opposite direction does not qualify too. The others
  are counted in the summary. See "Possible leaks" on the Writing rules page.
- `--changed-from` now finds changed files when the project is in a
  subdirectory of the repository. Before, it built wrong paths, reported
  no violations and passed. It also includes staged, unstaged and untracked
  files now, not only commits, so it works before you commit. (#198)
- `archetype check --group <name>` with a group no rule is registered
  under now prints `Error: no rules in group '<name>'. Available groups:
  ...` and exits `1`, instead of reporting zero rules and exiting `0`.
  A typo in a CI command no longer looks like a pass. (#186)
- A rule that runs past its `@rule(timeout=...)` no longer keeps running in the
  background (#139). The built-in rules and the `imports()` DSL check the
  deadline as they walk the graph and stop soon after it passes. Your own code
  inside a rule, such as a `time.sleep` or a custom loop, still can't be
  interrupted.
- `archetype init --infer` no longer puts `settings` or `config` on top of
  the layer order. Packages named `settings`, `config`, `conf`,
  `configuration` or `constants` are treated as shared: every layer may
  import them. When the best layer order still has more than 10 imports
  going upward, no layers rule is proposed, and the generated file explains
  why.
- `archetype init --infer` says "1 of them closes" instead of "1 of them
  close" when one import cycle closes only through imports inside functions.
- Dates in `@since` and `@escalate` must use ASCII digits. A date such as
  `000١-01-01` (with an Arabic-Indic digit) was accepted and read as
  `0001-01-01`.
- Moving an import to another line no longer makes `--baseline` report it
  as new. Old baseline files still work, and an extra import of the same
  module still counts as new. (#124)
- Hidden folders (any name starting with a dot, such as `.github`,
  `.semgrep` or `.claude`) are skipped when looking for modules. Scripts in
  them were counted as a second top-level package, which stopped
  `archetype init --infer` from finding the layers inside the real one.
- `no_cycles()` on a graph with more than 1000 cycles reports one short
  cycle for each group of modules that import each other, with the modules
  that tie the group together, instead of the first 1000 chains, which
  mostly started at the same import.
- Cycles are shown as paths (`a → b → a`) in text output. The stored
  message is unchanged, so baselines still match.
- A file that fails to parse now says which Python read it, and to run
  archetype with a newer Python when the file uses newer syntax such as
  `def f[T]()`.
- A rule pattern that matches no modules (for example `tests.**` when
  `tests/` is out of scope) is now reported as a warning on every entry
  point, including the pytest plugin and custom checks using
  `project.modules(...)`, instead of passing silently. Hatch `lib/`
  layouts (`packages = ["lib/myapp"]`) keep their package modules in the
  graph.
- The import graph cache now notices a file whose content changed but
  whose modification time did not, instead of reusing a stale graph. (#191)
- `classes_in()` and `functions_in()` violations no longer repeat the
  file's absolute path in the message. The file is shown once, relative to
  the project, like every other violation. (#192)

### Changed
- Building the import graph is much faster (#130): a project of 10,000 modules
  went from 54 s to about 4 s on the benchmark machine, and the build now
  takes about as long as parsing the files. The project is walked once, paths
  are resolved only for links, and files are read ahead in threads. The graph
  itself is unchanged.
- `must_not_depend_on()` searches only from modules that can reach the target,
  so a rule that holds needs one search instead of one per module (#130).
- The graph cache no longer reads files in ignored folders such as
  `node_modules`, and now notices changes in a project that itself lives under
  a folder named `venv` or `.venv` (#130).
- The inference summary says `Possible leaks` instead of `Likely leaks`, and
  the generated rules are grouped under "Possible leaks" and described as
  worth a look, an accident or a deliberate shortcut, instead of "most
  likely an accident".
- The import graph cache moved from the `.archetype_cache` file to
  `.archetype_cache/graph.json` (#129). Legacy pickle caches are ignored
  without deserializing them, and the graph is rebuilt.
- `no_cycles()` reports each group of modules that import each other (a
  strongly connected component) as one violation, with one short cycle
  through it, instead of one violation per cycle (#132). Its fingerprint is
  the group's sorted modules: a baseline keeps it suppressed while the cycles
  inside it change, and reports it again when a module joins it. Cycle entries
  in existing baselines no longer match: regenerate the baseline, or pass
  `report="cycles"` to keep the old violations. With `--changed-from`, a
  group is reported when any of its files changed. Finding the groups doesn't
  list any cycles, so the rule stays fast on heavily tangled code.
- The root `architecture.py` is left out of the import graph; a module named
  `architecture.py` inside a package is still analyzed. In flat layouts,
  root scripts and `tests/` are no longer modules unless they are explicitly
  listed in `packages`, which removes noisy "Did you mean" suggestions and
  false cycles through test helpers.
- The `[check]` table (`[tool.archetype.check]`) accepts every setting, not
  only `strict`, and wins over the same setting at the top level or in
  `[defaults]`. Before, a top-level `strict` won over `[check]`. Top-level
  settings now also apply alongside a `[defaults]` table instead of being
  ignored. See "Where settings come from" in the configuration docs. (#166)
- `must_not_depend_on()`, and the `indirect=True` chains of `are_ordered()`
  and `independent()`, now follow the `__init__.py` of every package above an
  imported submodule: `import pkg.child` depends on what `pkg/__init__.py`
  imports. The import graph is unchanged, so `must_not_import()` and the cycle
  checks still report the imports as written. (#151)
- `archetype init --infer` says when a cycle closes only through imports
  inside functions, and prefers a loop of module-level imports as the
  example.
- `archetype graph --format json` writes file paths relative to the project
  folder instead of absolute paths, so the export is the same on every
  machine and does not show where CI checked out the code. (#135)

## 0.7.1 - 2026-12-10

### Fixed
- The import graph cache now records the archetype version that built it,
  and is rebuilt after an upgrade instead of reusing a graph made by an
  older analyzer. (#129, #147, thanks @parrvchhibber54-source)

### Changed
- PyPI page: a terminal demo, a comparison with import-linter and Tach, and
  search keywords.

## 0.7.0 - 2026-12-09

### Upgrading from 0.6.0
- Imports under `if TYPE_CHECKING:` are no longer checked by rules. Set
  `include_type_checking_imports = true` to keep the old behavior.
- Rules that flag a direct import now report one violation per import
  statement. Baselines written with 0.6.0 still suppress what they recorded,
  but extra import sites of the same violation appear as new violations:
  regenerate the baseline with `--write-baseline` after upgrading.
- A file named `init.py` is now an ordinary module, not a package
  initializer.

### Added
- Public Python API: `archetype.run(path)` checks a project and returns a
  `Report` (results, failures, warnings, violations, `to_dict()`), honoring
  the same configuration as `archetype check`. (#126)
- `Project` objects (`Project.load()`, `using_project()`) replace the hidden
  module-level graph state, so several projects can be checked in one
  program, including from different threads. (#126)
- Documented custom-check contract: read the graph with `current_project()`,
  then return a list of `Violation` objects or call `fail()`. Built-in rules
  now raise `ArchitectureViolation`, a subclass of `AssertionError`. (#126)

- Imports are now recorded with a kind: `runtime`, `lazy` (inside a
  function) or `type_checking` (under `if TYPE_CHECKING:`), and every import
  statement of an edge is kept, not only the first. `Project.import_sites()`
  returns them, and `archetype graph` exports them. (#125)
- `include_type_checking_imports` setting, and `include_type_checking`
  argument on `archetype.run()` and `Project.load()`, to check type-checking
  imports like any other import. (#125)
- `layers(...).are_ordered(indirect=True)` and `independent(..., indirect=True)`
  also report chains through modules outside the listed layers or packages,
  such as `db → utils → api`. Direct-only checking stays the default.
- `no_cycles(pattern, allow_init_cycles=True)` allows a package's
  `__init__.py` and one of its own submodules to import each other, as Flask
  blueprints do. Longer cycles are still reported.
- `Violation.target`: the imported module a violation is about. Built-in
  rules set it, and custom checks can.

### Changed
- Minimum dependency versions are now declared: `networkx>=3.0`,
  `click>=8.1`, `rich>=13.0`. (#142)
- Imports under `if TYPE_CHECKING:` are no longer checked by rules, since they
  never run. This removes false layer violations and import cycles in typed
  codebases. (#125)
- Rules that flag a direct import (`must_not_import`, `must_only_import_from`,
  `max_depth`, `layers`, `module(...).only_imported_within`, `independent`,
  `deprecated`, `public_api`) report one violation per import statement
  instead of one per imported module, so a run shows every place to fix.
  Existing baselines keep suppressing the violations they recorded; newly
  reported sites appear as new violations. (#125)
- Reports take a violation's import target from `Violation.target` instead
  of guessing it from the message. Transitive violations now report the
  module they reach as `target` in JSON and SARIF (previously `<unknown>`),
  and custom checks without a `target` show their own message in text
  output instead of a guessed `imports <module>`.

### Fixed
- A Python file that can't be read or parsed now stops the run with
  `Error: failed to parse <file>: <reason> (line, column)` instead of a
  traceback, in `check`, `doctor` and `graph`. (#60)
- `--changed-from` now reports a cycle or transitive-dependency violation
  when any file along its import path changed, not only the file it is
  anchored to. (#133)
- `init.py` is treated as an ordinary module. Only `__init__.py` makes a
  package. (#123)
- In a from-import that mixes submodules and other names, such as
  `from pkg import submodule, helper`, the import of `pkg` itself is now
  kept in the graph. (#119)
- Text reports for `must_not_depend_on()` show the full import chain
  instead of a single guessed target. (#113)
- `module(...).only_imported_within(parent)` no longer reports the protected
  package importing its own submodules when `parent` does not contain it.
- Violations with `line=0` (whole-file violations, such as fan-in limits)
  show their file in text output instead of `module -> module: ...`.
- The pytest plugin now applies the `exclude` and `cache` settings from
  `archetype.toml` or `[tool.archetype]`, like `archetype check` does.
- The pytest plugin now checks each `architecture.py` against its own
  project. Previously, with several `architecture.py` files in one run,
  every rule ran against the project collected last. (#126)

### Documentation
- Documentation site at https://mossabarektout.github.io/archetype-py/, built
  with MkDocs Material and deployed to GitHub Pages on every push to `main`.
  New pages: installation, quick start, a step-by-step tutorial, how
  archetype works, architecture patterns (layered, hexagonal, clean, modular
  monolith, Django), adopting archetype in an existing codebase, a
  configuration reference, an API reference generated from docstrings, and
  FAQ and troubleshooting.
- Docs pages for writing custom checks (with a cookbook: banned third-party
  packages, module size, private names, cycles between packages), setting up
  a monorepo, excluding generated code, migrating from import-linter and
  Tach, upgrading between versions, and performance. Added FastAPI and Flask
  architecture patterns, Jenkins, CircleCI and editor setup, how
  baselines match violations, and import kinds.
- Documented `@rule(timeout=...)`, `--workers`, `--version`, how pytest
  reports warning and skipped rules, and `are_adjacent()` for strict layering
  in the recipes.
- Added `docs/recipes.md` with copy-paste rules for forbidden layer imports,
  import cycles, and protected internal modules, linked from the README. (#75)

## 0.6.0 - 2026-10-23

### Added
- `archetype --version` prints the installed version.
- Added a composite GitHub Action (`action.yml`) so CI setup is one line
  (`uses: MossabArektout/archetype-py@v0.6.0`) instead of a hand-copied
  checkout/setup-python/install/run block. Any release tag from `v0.6.0`
  onward can be used as the ref.
- `archetype init --infer` generates an `architecture.py` from the project's
  current import graph. It rolls module imports up to top-level packages
  and infers:
  - a `layers()` rule from the longest downward dependency chain,
  - an `independent()` rule for packages that never reach each other,
  - `module().only_imported_within()` rules for `internal` / `_private`
    packages only used by their parent,
  - `no_cycles()`, as a warning when cycles already exist,
  - warning rules for likely leaks: rare imports that close a loop
    between packages, found by cutting the lightest import edges on each
    loop.

  Every generated rule is executed before the file is written. Rules that
  fail on today's code are marked `@warn`, so the first `archetype check`
  never fails. The file is commented with the evidence for each rule
  (import counts, leak locations, example cycles). Test, docs, example,
  benchmark, and script code is left out of inference.
- `archetype init --dry-run` prints the generated file instead of writing it
  (with or without `--infer`).
- `independent([...])` rule helper: sibling packages must not import each
  other. Every cross-package import is reported.
- Property-based fuzz tests (`tests/test_fuzz.py`, using Hypothesis) for
  module patterns, `@since` / `@escalate` dates, `archetype.toml` config,
  CODEOWNERS, and exclude patterns. `hypothesis` is now a dev dependency.

### Fixed
- `find_matching_nodes()` / `pattern_to_regex()` could disagree with
  `matches_pattern()` on descendant names containing a newline (e.g.
  `"myapp.\n"` under `myapp`), because the compiled regex's `.` did not
  match newlines. Found by the new fuzz tests; ordinary module names were
  never affected.
- `no_cycles()` could hang on heavily tangled import graphs, because it
  enumerated every elementary cycle (a 100-module package such as `rich`
  has millions). Enumeration now stops after 1000 cycles and says so.
  Graphs with fewer cycles report exactly the same violations as before, so
  existing baselines are unaffected.
- Import-cycle violations now name the imported module in text output
  (`imports myapp.b`) instead of `imports <unknown>`.

## 0.5.0 - 2026-08-29

### Documentation
- Filled in `BENCHMARKS.md` with real measurements from
  `benchmarks/run_benchmarks.py` (previously a stub table of dashes),
  including notes on what the numbers do and don't represent (a cold,
  no-cache run; roughly 10-15% run-to-run variance at this scale).

### Fixed
- Fixed a flaky test suite failure on macOS CI (no product behavior
  changed): five rule-timeout tests used a 10ms timeout against a 50ms
  sleep, a 40ms margin too tight for a shared/virtualized CI runner's
  scheduling jitter, occasionally reporting a rule as passed when it
  should have timed out. Widened the margin to 50ms vs 500ms.
- `archetype check --format json` now always emits forward-slash paths in
  the `file` field, matching the documented contract. Previously, running
  on native Windows Python emitted backslash paths instead.
- Fixed a `UnicodeEncodeError` crash on Windows when `archetype check` runs
  without a real console attached (for example, under a pre-commit hook, or
  with output redirected/piped) and the process falls back to a legacy
  codepage such as cp1252 that cannot represent report symbols like `✓`.
  The CLI now forces UTF-8 stdout/stderr on Windows.

### Changed
- Raised the PyPI `Development Status` classifier from `3 - Alpha` to
  `4 - Beta`, and added explicit `Programming Language :: Python :: 3.11`
  / `3.12` classifiers matching the versions actually tested in CI.
- Expanded CI to run the full test suite on Windows and macOS in addition
  to Linux, and added Python 3.13 and 3.14 to the version matrix (12
  OS/version combinations total). Also added `Programming Language ::
  Python :: 3.13` / `3.14` classifiers now that those versions are
  covered. Previously CI only ran on `ubuntu-latest` with Python 3.11 and
  3.12, which is how a Windows-only crash (see Fixed, above) went
  undetected until it was found manually.

### Added
- Added test coverage measurement (`pytest-cov`): CI now runs the suite
  with branch coverage and fails if it drops below 78% (current: ~84%).
  Coverage config excludes `archetype`'s own `pytest11` plugin from the
  outer test run (`-p no:archetype`), since loading it there imports
  several modules before coverage.py starts tracing and would otherwise
  misreport them as 0% covered; this has no effect on which tests run.
  A `coverage.xml` artifact is uploaded from the Linux/3.12 CI job for
  inspection or later use with an external coverage service.
- Added a `py.typed` marker and the `Typing :: Typed` classifier, so type
  checkers (mypy, pyright) treat Archetype as a typed package instead of
  falling back to `Any` for everything it exports.
- Added `layers([...]).are_adjacent()`, a strict variant of `are_ordered()`
  that also rejects layer-skipping imports (e.g. an API layer reaching
  straight past a services layer into the DB layer), requiring every
  cross-layer import to route through the layer directly below it.
- Added `imports(...).max_depth(n)` to cap how many dotted segments deep an
  import target may reach.
- Added `imports(...).fan_in_at_most(n)` and `imports(...).fan_out_at_most(n)`
  to flag modules with too many importers or too many dependencies, pointing
  the violation at the module's own defining file.
- Added `deprecated(pattern, sunset=..., reason=...)` for flagging imports of
  a deprecated module or package from outside itself, with a message that
  counts down to (or reports overdue past) the sunset date. Combine with
  `@escalate(warn_until=...)` to turn a warning into a hard failure exactly
  on the sunset date.
- Added `public_api(pattern).enforce()` for declaring and enforcing a
  package's public interface from its `__all__`. Any import that reaches
  past a package's declared `__all__` into an internal submodule is a
  violation, regardless of which module does the reaching. A submodule can
  itself be declared public by listing its name in `__all__`.
- Added `archetype completion [bash|zsh|fish]` for generating shell
  tab-completion scripts (auto-detects the shell from `$SHELL` when omitted).
- Added a `.pre-commit-hooks.yaml` manifest so Archetype can be added to
  `.pre-commit-config.yaml` like any other pre-commit tool, instead of only
  through the built-in `archetype install-hook` installer.
- Added per-rule `error`, `warning`, and `off` policies via `archetype.toml`
  for gradual rule adoption and rollout control. (#64)
- Added `archetype.rule.use()` for adopting shared, installable rule
  packages across multiple repositories without copy-pasting
  `architecture.py` rules. Registering two different rules under the same
  name now raises a clear error instead of silently shadowing one of them.
- Added `@escalate(warn_until="YYYY-MM-DD")` for scheduling a rule to
  transition from warning-only to a hard failure automatically on a given
  date, for rolling out new org-wide rules without a flag day. Added an
  `escalate_date` field to the JSON and SARIF report contracts.
- Added CODEOWNERS-aware violation routing: when a `.github/CODEOWNERS`,
  `CODEOWNERS`, or `docs/CODEOWNERS` file is present, violations are
  annotated with the owning team/user in text, JSON, SARIF, and GitHub
  Actions inline annotation output. No configuration required.
- Added trend reporting: `archetype check --record-trend <file>` appends
  each run's violation counts to a JSON Lines history file, and
  `archetype trend <file>` renders it as a table with a sparkline and the
  overall change from first to latest run (or `--format json` for raw
  series data). No new analysis — reuses the count already computed for
  the JSON report contract.

### Documentation
- Added GitLab CI and Azure Pipelines examples alongside the existing
  GitHub Actions one, so teams on those platforms don't have to translate
  the job syntax themselves.
- Documented current `archetype check` flags, including `--group`,
  `--format json`, `--quiet`, and `--no-cache` examples. (#42)
- Added a FastAPI example under `examples/fastapi/` with a realistic
  `architecture.py` covering layer ordering, forbidden imports, and cycle
  detection. (#71)
- Documented the built-in `archetype install-hook` pre-commit hook, including
  verification steps, `PATH` requirements, and coexistence with existing
  hooks. (#76)
- Added an `examples/shared-rules/` walkthrough for publishing an
  installable, shared rule package and adopting it across repositories.

## 0.4.0 - 2026-07-05

### Added
- `archetype doctor` command for inspecting detected layout, package roots,
  modules, import edges, config source, excludes, cache status, layers, and
  internal packages.
- `archetype graph` command for exporting the discovered import graph as
  Mermaid or JSON.
- Unmatched pattern diagnostics for rule source, target, allowed, layer,
  boundary, cycle, and naming patterns.
- Pattern suggestions for likely misspellings when a rule pattern matches no
  modules.
- JSON report schema v2 with violation `file`, `line`, `target`, and per-rule
  `diagnostics` fields.

### Changed
- Transitive dependency violations now point to the first import statement in
  the forbidden dependency path.
- Layering violations now include the source file and line for the offending
  import.
- Circular import violations now include a source file and line instead of
  reporting `<unknown>`.
- Rules with unmatched patterns now report as warnings instead of silently
  passing.

## 0.3.0 - 2026-05-26

### Added
- Git pre-commit hook integration via `archetype install-hook`.
- GitHub PR inline annotations support with `--github-annotations`.
- Baseline mode for legacy repositories via `--write-baseline` and `--baseline`.
- Project config defaults through `archetype.toml`.
- Exclude paths support via CLI (`--exclude`) and config.
- Versioned JSON contract with explicit `schema_version`.
- Namespace package and monorepo layout support improvements.
- Changed-files mode with `--changed-from <git-ref>`.

### Changed
- CI/release workflows expanded to cover new check and packaging behaviors.

## 0.1.0 - 2026-05-09

### Added
- Introduced static import graph analysis that maps module dependencies without executing application code.
- Added a rule authoring model using `@rule` decorators and a central registry so architectural checks are defined as plain Python.
- Shipped a readable query DSL with project loading, import constraints, and cycle checks for writing architecture policies.
- Added a CLI command (`archetype check`) that discovers `architecture.py`, executes rules, and returns CI-friendly exit codes.
- Added a pytest plugin that auto-collects `architecture.py` rules as native pytest test items with readable failure output.
- Added a shared reporting layer for consistent violation formatting across CLI and pytest execution paths.
- Added built-in rule packs for layering constraints, module boundaries, naming conventions, and circular import detection.
- Added test fixtures and comprehensive pytest coverage for graph construction, DSL behavior, CLI behavior, plugin collection, and built-in rules.
- Added GitHub Actions workflows for reusable architecture checks in downstream projects and matrix CI for Archetype development.
- Added packaging and release automation for PyPI publication using GitHub Actions Trusted Publishing.


## 0.1.1 — 2026-05-09

### Fixed
- Updated contributing link to correct GitHub repository URL
- Fixed badge URLs to point to correct repository
- Updated project links in pyproject.toml

## 0.2.0 — 2026-05-13

### Added
- @warn decorator for non-blocking rule violations that report
  without failing CI
- @skip decorator to temporarily disable a rule with an optional
  reason string
- @since decorator to enforce rules only on files modified after
  a given date using git history
- Glob pattern support for module matching with single star and
  double star wildcards
- Rule grouping with group context manager and --group CLI flag
- archetype init command to scaffold architecture.py by detecting
  project structure automatically
- Performance benchmarking suite in benchmarks/ folder
- Improved error messages when load_project has not been called

### Changed
- Summary line now includes warned and skipped counts
- Reporter output organized by group when rules use group context manager
- pytest plugin node IDs include group name when present


## 0.2.3 — 2026-05-16

### Added
- archetype init command for scaffolding
- --quiet flag to show only failures and warnings
- --format json flag for machine-readable output
- --no-cache flag to force fresh graph rebuild
- --group flag to run specific rule groups only
- must_not_depend_on for transitive dependency checking
- Import graph caching for faster repeat runs
- File path and line number in violation messages

### Fixed
- src layout detection in archetype init
- Verbose violation messages now concise and scannable
- --quiet flag correctly filters JSON output
- Naming convention violation message format cleaned up

# Report formats

Machine-readable output for CI systems, code scanning, and dashboards.

## JSON report contract

`archetype check --format json` emits a versioned report contract.

Current report schema:

```text
schema_version: 3
```

Top-level fields:

- `schema_version`: report contract version
- `summary`: counts for passed, failed, warned, skipped, timed out, and total rules. The `timed_out` count is separate from `failed`.
- `violations`: total, new, and baseline-suppressed violation counts
- `rules`: per-rule results
- `scope`: optional changed-files metadata when `--changed-from` is used

Each rule includes:

- `name`
- `status`
- `error` when a rule raises an exception, with its `type` and `message`
- `timeout_seconds` when the status is `timeout`
- `group`
- `since_date`
- `escalate_date`
- `policy`
- `violations`
- `diagnostics`: warnings about the rule itself, such as a pattern that matched no modules or a stale `Allow` exception
- `allowed`: imports the rule would report but an [`Allow` exception](rules.md#allowing-specific-imports) permits, each with `module`, `file`, `line`, `target` and `reason`

Each violation includes:

- `module`
- `file`: the path relative to the project folder, with forward slashes, so the report is the same on every machine. A file outside the project folder keeps its absolute path. `null` when the violation has no file.
- `line`
- `target`
- `import_kind`: how the import at `file` and `line` runs: `runtime`, `lazy` (inside a function) or `type_checking`. See [Import kinds](concepts.md#import-kinds). For a chain or a cycle, it is the kind of the first import. `null` when the violation is not about an import.
- `message`
- `owners`: CODEOWNERS entries matching the violation's file, if a
  [CODEOWNERS file](integrations.md#codeowners-integration) is present (empty otherwise)

Example:

```json
{
  "schema_version": 3,
  "summary": {
    "passed": 2,
    "failed": 1,
    "warned": 0,
    "skipped": 0,
    "timed_out": 0,
    "total": 3
  },
  "violations": {
    "total": 1,
    "new": 1,
    "suppressed": 0
  },
  "rules": [
    {
      "name": "api-must-not-import-db",
      "status": "failed",
      "group": "Layer boundaries",
      "since_date": null,
      "escalate_date": null,
      "policy": "error",
      "violations": [
        {
          "module": "myapp.api.users",
          "file": "myapp/api/users.py",
          "line": 7,
          "target": "myapp.db.internal.session",
          "import_kind": "runtime",
          "message": "Module 'myapp.api.users' must not import 'myapp.db' (found import to 'myapp.db.internal.session').",
          "owners": ["@acme/api-team"]
        }
      ],
      "diagnostics": [],
      "allowed": []
    }
  ]
}
```

Non-breaking additions keep the same schema version. Breaking shape changes increment `schema_version`.

Note: `archetype graph --format json` has its own graph export schema.

## SARIF output

`archetype check --format sarif` emits SARIF 2.1.0 JSON for GitHub Code Scanning and other SARIF-compatible tools.

```bash
archetype check . --format sarif > archetype.sarif
```

Each Archetype rule is emitted as a SARIF rule descriptor using the rule name as the stable `ruleId`. Each violation is emitted as a SARIF result with a readable message, severity level, source module, imported target, and file/line location when available.

When checking a subfolder of a Git worktree, SARIF locations and GitHub
annotations use paths relative to the repository root. Outside Git, they use
the checked project folder. JSON report paths remain project-relative.

If a rule crashes or times out, its SARIF result points to the rules file (`architecture.py`). A crash uses the rule's configured severity. A timeout always has level `error`, even for a warning rule, because it fails the check. The message names the rule and the reason. The result properties include the same `error` or `timeout_seconds` as the JSON report.

An import allowed by an [`Allow` exception](rules.md#allowing-specific-imports) is also emitted, with a `suppressions` entry (`kind: inSource`, `status: accepted`) whose `justification` is the exception's reason. GitHub Code Scanning shows such results as dismissed rather than as open alerts.

## Import graph export

Mermaid output is useful for docs:

```bash
archetype graph . --format mermaid
```

```mermaid
graph LR
  m_myapp_api["myapp.api"]
  m_myapp_services["myapp.services"]
  m_myapp_db["myapp.db"]
  m_myapp_api --> m_myapp_services
  m_myapp_services --> m_myapp_db
```

JSON output is useful for integrations:

```bash
archetype graph . --format json
```

The graph export includes `nodes` and `edges`. Each edge has `source`, `target`, `file`, `line`, `kind`, `count` (how many module imports it stands for, see `--collapse-to`) and `sites` (every import statement behind it). File paths are relative to the project folder, so the export is the same on every machine and does not show where CI checked out the code. With `--highlight-violations`, each edge also has `violation: true` or `false`.

Graphviz DOT output works with `dot` and any tool that reads DOT:

```bash
archetype graph . --format dot | dot -Tsvg > graph.svg
```

HTML output is one page that works offline: it loads nothing from the network, so you can attach it to a CI run or open it from disk.

The page opens with a **diagram** of your packages. Each package is above the ones it imports, except in cycles, and thicker arrows stand for more imports. A dashed blue arrow goes back up: it closes a cycle. A label such as **3 in** means that three packages import it. In a large project, the diagram shows the packages with the most imports between them and their strongest connections. It says how many connections it draws, and lists the other packages below. Packages whose names start the same way can share a box, such as `plugins_db_*`. A project with a single package gets a diagram of modules instead.

- **Know where to start:** the side panel lists the modules imported the most, and the packages that import each other.
- **See one package:** click it. What imports it is on the left, what it imports is on the right. Click one of those to list the imports between the two, with the file and line of each.
- **See one module:** click it in a package, in the side panel, or in the search results. Its imports are drawn the same way. When there are too many to read, they are grouped by package: click a package to see its modules.
- **Go back:** use the path at the top, or press Escape.
- **See what a change can affect:** open a module, then click **Show impact** in the side panel. Three columns show the modules that import it directly, through one other module, and through two or more. Click one of them to see the chain of imports that connects the two. This follows imports, so it shows what could break, not what will. Imports for type checking only are left out. For a package's `__init__.py`, modules that only import something inside the package are not counted, even though Python runs that file for them too.
- **Find a module:** press `/` and type part of its name. Press Enter to go to the first match, or pick one with the arrow keys. Enter again goes to the next one, Shift+Enter to the previous one.
- **See what breaks a rule:** with `--highlight-violations`, the side panel starts with the list of imports that break a rule, and they are drawn in red.

**All modules** switches to a map of every module. Inside a package, the more modules import a module, the larger it is. The color is also stronger the more modules import it, and that compares across the whole project. Scroll to zoom, drag to move, and click the name of a package to fill the window with it. When there is no room to name every module, the ones imported the least share a block such as **+12 more**. Selecting a module colors what it imports blue and what imports it amber, and **Show impact** spreads over the whole map. On a phone, the page opens with this map.

With the keyboard, press Tab to reach the diagram or the map. On the map, the arrow keys move between modules, Enter selects one, and `+`, `-` and `0` zoom. The page follows the light or dark theme of your system, and a button switches between them.

```bash
archetype graph . --format html > graph.html
```

### Large graphs

A whole-project graph becomes hard to read beyond about 50 modules. Two options cut it down, and they work with every format.

`--focus PATTERN` keeps the modules matching `PATTERN` and the modules within `--depth` imports of them, in both directions: what they import and what imports them. `--depth` defaults to 1. Patterns are the same as in rules, so `--focus "myapp.api.*"` works, and `--focus` can be repeated.

```bash
archetype graph . --focus myapp.billing --depth 2 --format html > billing.html
```

`--collapse-to N` merges modules into packages `N` names deep. With `--collapse-to 2`, `myapp.api.views` and `myapp.api.forms` become one `myapp.api` node, labelled with how many modules it holds. Each edge shows how many module imports it stands for, and imports inside one package disappear.

```bash
archetype graph . --collapse-to 2
```

```mermaid
graph LR
  m_myapp_api["myapp.api (6 modules)"]
  m_myapp_db["myapp.db (3 modules)"]
  m_myapp_services["myapp.services (4 modules)"]
  m_myapp_api -->|5| m_myapp_services
  m_myapp_services -->|7| m_myapp_db
```

When both are given, `--focus` is applied first, to module names.

### Showing violations

`--highlight-violations` runs the rules in `architecture.py` and colours red the imports that break them. For a violation along a chain of imports, such as a cycle or a `must_not_depend_on()` path, every import in the chain is coloured. The command still exits `0`: use `archetype check` to fail a build.

```bash
archetype graph . --highlight-violations --format html > graph.html
```

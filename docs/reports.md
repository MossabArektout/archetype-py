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

The page is a map of your project. Each package is a box with its modules inside, and packages sit above the ones they import: entry points at the top, the code everything relies on at the bottom. A project with a single package gets one row of modules per level instead.

- **See one module's imports:** point at it. What it imports turns blue, and what imports it turns amber. Click it to keep that view and list both in the side panel, with the file and line of each import. Click a name in the list to go to that module, and press Escape to go back.
- **See what a change can affect:** click a module, then **Show impact** in the side panel. Every module that imports it, directly or through others, lights up, lighter with each step away. Click one of them to see the chain of imports that connects the two. This follows imports, so it shows what could break, not what will. Imports for type checking only are left out. For a package's `__init__.py`, modules that only import something inside the package are not counted, even though Python runs that file for them too.
- **Find a module:** type part of its name, then press Enter to go to the first match. Enter again goes to the next one, Shift+Enter to the previous one, and so do the arrow buttons. `/` moves to the search box.
- **See what matters first:** with nothing selected, the side panel lists the imports that break a rule (with `--highlight-violations`) and the modules imported the most.

With 100 imports or more, only the arrows that break a rule are drawn at first. **Show all arrows** draws the rest, and **Reset view** goes back to the start.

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

"""Import parsing and dependency graph construction from Python source files."""

from __future__ import annotations

import ast
import os
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import networkx as nx

from archetype.analysis.ast_utils import read_source
from archetype.analysis.path_filters import is_path_excluded, normalize_exclude_patterns
from archetype.config import resolve_packages

_IGNORED_DIRS = {
    "__pycache__",
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    ".env",
    ".tox",
    "node_modules",
}


def _is_ignored_dir(name: str) -> bool:
    """Return whether a directory is skipped while looking for modules.

    Besides the fixed list, every hidden directory (``.github``, ``.semgrep``,
    ``.claude`` ...) is skipped: a name starting with a dot cannot be imported,
    so the files inside are scripts or tool config, not modules of the project.
    """
    return name in _IGNORED_DIRS or name.startswith(".")


def _in_ignored_dir(path: Path, root: Path) -> bool:
    """Return whether any directory of path below root is ignored.

    Only the parts below root count, so a project that itself lives under a
    hidden directory (``~/.local/src/app``) is still analyzed.
    """
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        parts = path.parts
    directories = parts[:-1] if path.suffix == ".py" else parts
    return any(_is_ignored_dir(part) for part in directories)


IMPORT_KIND_RUNTIME = "runtime"
"""An import that runs when its module is imported."""

IMPORT_KIND_LAZY = "lazy"
"""An import inside a function body: it runs only when the function is called."""

IMPORT_KIND_TYPE_CHECKING = "type_checking"
"""An import under ``if TYPE_CHECKING:``: it never runs, type checkers read it."""

IMPORT_KINDS = (IMPORT_KIND_RUNTIME, IMPORT_KIND_LAZY, IMPORT_KIND_TYPE_CHECKING)

# How strongly each kind ties two modules together. An edge's kind is the
# strongest kind among its import sites.
_KIND_STRENGTH = {
    IMPORT_KIND_TYPE_CHECKING: 0,
    IMPORT_KIND_LAZY: 1,
    IMPORT_KIND_RUNTIME: 2,
}

_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

# ``from __future__ import ...`` turns on compiler features; it is not a
# dependency, so it is never recorded as an external import.
_NOT_DEPENDENCIES = frozenset({"__future__"})


def _is_type_checking_test(test: ast.expr) -> bool:
    """Return whether an ``if`` test is ``TYPE_CHECKING`` or ``<module>.TYPE_CHECKING``."""
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False


def _iter_import_nodes(
    tree: ast.AST,
) -> Iterator[tuple[ast.Import | ast.ImportFrom, str]]:
    """Yield every import statement in ``tree`` with its kind, in source order.

    An import in the body of ``if TYPE_CHECKING:`` is ``type_checking``
    (its ``else`` branch runs normally). Otherwise an import anywhere inside
    a function is ``lazy``, and any other import is ``runtime``.
    """
    found: list[tuple[ast.Import | ast.ImportFrom, str]] = []
    stack: list[tuple[ast.AST, bool, bool]] = [(tree, False, False)]
    while stack:
        node, in_function, in_type_checking = stack.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if in_type_checking:
                kind = IMPORT_KIND_TYPE_CHECKING
            elif in_function:
                kind = IMPORT_KIND_LAZY
            else:
                kind = IMPORT_KIND_RUNTIME
            found.append((node, kind))
            continue
        if isinstance(node, ast.If) and _is_type_checking_test(node.test):
            stack.extend((child, in_function, True) for child in node.body)
            stack.extend((child, in_function, in_type_checking) for child in node.orelse)
            continue
        child_in_function = in_function or isinstance(node, _FUNCTION_NODES)
        stack.extend(
            (child, child_in_function, in_type_checking)
            for child in ast.iter_child_nodes(node)
        )
    found.sort(key=lambda item: (item[0].lineno, item[0].col_offset))
    yield from found


def _strongest_kind(sites: list[dict[str, Any]]) -> str:
    return max(
        (str(site.get("kind", IMPORT_KIND_RUNTIME)) for site in sites),
        key=lambda kind: _KIND_STRENGTH.get(kind, _KIND_STRENGTH[IMPORT_KIND_RUNTIME]),
    )


def _summarize_edge(sites: list[dict[str, Any]]) -> dict[str, Any]:
    """Return edge attributes for an edge with the given import sites.

    ``file`` and ``line`` point at the first site of the edge's strongest
    kind, so a rule that reports one location per edge points at the import
    that matters most.
    """
    kind = _strongest_kind(sites)
    primary = next(site for site in sites if site.get("kind", IMPORT_KIND_RUNTIME) == kind)
    return {
        "file": primary["file"],
        "line": primary["line"],
        "kind": kind,
        "sites": sites,
    }


def edge_import_sites(graph: nx.DiGraph, source: str, target: str) -> list[dict[str, Any]]:
    """Return every recorded import site of the edge ``source -> target``.

    Each site is a dict with ``file``, ``line`` and ``kind``. Graphs built
    before sites were recorded only carry one location; it is returned as a
    single runtime site.
    """
    edge_data = graph.get_edge_data(source, target, default=None)
    if edge_data is None:
        return []
    sites = edge_data.get("sites")
    if sites:
        return [dict(site) for site in sites]
    return [
        {
            "file": edge_data.get("file"),
            "line": edge_data.get("line") or 0,
            "kind": edge_data.get("kind", IMPORT_KIND_RUNTIME),
        }
    ]


EXTERNAL_IMPORTS_KEY = "external_imports"
"""Key in ``graph.graph`` that holds imports of modules outside the project.

The value maps a local module to ``{imported module: edge attributes}``, with
the same ``file``, ``line``, ``kind`` and ``sites`` attributes as a graph
edge. External modules are not nodes, so cycle, layer and fan-in/fan-out
checks never see them; only the checks that name a target read this table.
"""


MISROOTED_IMPORTS_KEY = "misrooted_imports"
"""Key in ``graph.graph`` that holds the project's own imports archetype could not resolve.

An absolute import such as ``app.models`` is *misrooted* when the project has
that module under a longer name, such as ``backend.app.models``: the code is
written for an import root (``backend/``) that is not the one archetype is
analyzing from, so the import resolves to nothing and no rule sees it. The
value maps the imported name to ``{"local": <module archetype knows>,
"import_root": <directory the code imports from>, "sites": [...]}``, where each
site has the importing ``module``, ``file`` and ``line``.
"""


def misrooted_imports(graph: nx.DiGraph) -> dict[str, dict[str, Any]]:
    """Return the misrooted imports recorded on ``graph`` (see ``MISROOTED_IMPORTS_KEY``)."""
    table = graph.graph.get(MISROOTED_IMPORTS_KEY)
    return table if isinstance(table, dict) else {}


def external_imports(graph: nx.DiGraph) -> dict[str, dict[str, dict[str, Any]]]:
    """Return the external imports recorded on ``graph``, by importing module.

    Graphs built before external imports were recorded return an empty dict.
    """
    table = graph.graph.get(EXTERNAL_IMPORTS_KEY)
    return table if isinstance(table, dict) else {}


def external_import_sites(
    graph: nx.DiGraph, source: str, target: str
) -> list[dict[str, Any]]:
    """Return every import site through which ``source`` imports external ``target``."""
    data = external_imports(graph).get(source, {}).get(target)
    if data is None:
        return []
    return [dict(site) for site in data.get("sites", [])]


def without_type_checking_imports(graph: nx.DiGraph) -> nx.DiGraph:
    """Return a copy of ``graph`` without imports that only run under type checking.

    Edges whose only sites are ``type_checking`` are removed. On the
    remaining edges, ``type_checking`` sites are dropped and the ``file``,
    ``line`` and ``kind`` attributes are recomputed from what is left.
    Every module stays a node. External imports are filtered the same way.
    """
    runtime_graph = nx.DiGraph()
    runtime_graph.graph.update(graph.graph)
    runtime_graph.add_nodes_from(graph.nodes(data=True))
    for source, target in graph.edges:
        sites = [
            site
            for site in edge_import_sites(graph, source, target)
            if site.get("kind") != IMPORT_KIND_TYPE_CHECKING
        ]
        if sites:
            runtime_graph.add_edge(source, target, **_summarize_edge(sites))

    runtime_external: dict[str, dict[str, dict[str, Any]]] = {}
    for source, targets in external_imports(graph).items():
        for target, data in targets.items():
            sites = [
                dict(site)
                for site in data.get("sites", [])
                if site.get("kind") != IMPORT_KIND_TYPE_CHECKING
            ]
            if sites:
                runtime_external.setdefault(source, {})[target] = _summarize_edge(sites)
    runtime_graph.graph[EXTERNAL_IMPORTS_KEY] = runtime_external
    return runtime_graph


class ImportGraphBuildError(ValueError):
    """Raised when a Python file cannot be read or parsed for graph building."""


def _syntax_error_location_parts(exc: SyntaxError) -> list[str]:
    location_parts = []
    if exc.lineno is not None:
        location_parts.append(f"line {exc.lineno}")
    if exc.offset is not None:
        location_parts.append(f"column {exc.offset}")
    return location_parts


def _syntax_error_reason(exc: SyntaxError) -> str:
    location_parts = _syntax_error_location_parts(exc)
    location = f" ({', '.join(location_parts)})" if location_parts else ""
    return f"{exc.msg}{location}"


def format_rules_syntax_error(file_path: Path, exc: SyntaxError) -> str:
    """Format a syntax error in a rules file without the newer-Python hint."""
    location_parts = _syntax_error_location_parts(exc)
    location = f" on {', '.join(location_parts)}" if location_parts else ""
    return f"{file_path.name} has a syntax error{location}: {exc.msg}"


def _exclude_hint(file_path: Path, exclude_root: Path | None) -> str:
    """Say how to leave a file out, with a pattern that matches exactly that file."""
    pattern = file_path.as_posix()
    if exclude_root is not None:
        try:
            pattern = file_path.resolve().relative_to(exclude_root.resolve()).as_posix()
        except ValueError:
            pass
    argument = f'"{pattern}"' if " " in pattern else pattern
    return (
        " If the file is not part of your code (a Python 2 script, a template), leave it out: "
        f'--exclude {argument} on the command line, or exclude = ["{pattern}"] '
        "in archetype.toml or [tool.archetype]."
    )


def _parse_python_file(
    file_path: Path, *, is_rules_file: bool = False, exclude_root: Path | None = None
) -> ast.AST:
    """Read and parse a Python file, raising ImportGraphBuildError on failure.

    ``exclude_root`` is the folder exclude patterns are matched against; the
    error for a file that does not parse suggests excluding it from there.
    """
    try:
        source = read_source(file_path)
    except OSError as exc:
        raise ImportGraphBuildError(f"failed to read {file_path}: {exc}") from exc
    try:
        return ast.parse(source, filename=str(file_path))
    except SyntaxError as exc:
        if is_rules_file:
            raise ImportGraphBuildError(format_rules_syntax_error(file_path, exc)) from exc
        running = f"{sys.version_info.major}.{sys.version_info.minor}"
        raise ImportGraphBuildError(
            f"failed to parse {file_path}: {_syntax_error_reason(exc)}. "
            f"archetype reads code with the Python it runs on ({running}). "
            "If this file is valid in a newer Python, for example generic "
            "syntax like def f[T](), run archetype with that Python version."
            + _exclude_hint(file_path, exclude_root)
        ) from exc


def path_to_module(file_path: Path, project_root: Path) -> str:
    """Convert a Python file path to its fully-qualified module path."""
    relative = file_path.relative_to(project_root).with_suffix("")
    parts = list(relative.parts)

    if file_path.name == "__init__.py":
        parts = parts[:-1]

    return ".".join(parts)


def resolve_relative_import(
    current_module: str, imported_module: str | None, level: int
) -> str:
    """Resolve a relative import into an absolute module path."""
    if level <= 0:
        return imported_module or current_module

    current_parts = [part for part in current_module.split(".") if part]
    drop_count = min(level, len(current_parts))
    base_parts = current_parts[:-drop_count]

    if imported_module:
        return ".".join(base_parts + imported_module.split("."))
    return ".".join(base_parts)


def _has_python_files(
    path: Path,
    *,
    project_root: Path,
    exclude_patterns: Iterable[str] | None = None,
) -> bool:
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)
    if not path.is_dir():
        return False
    for root, dirs, files in os.walk(path):
        dirs[:] = [directory for directory in dirs if not _is_ignored_dir(directory)]
        if normalized_excludes and is_path_excluded(
            Path(root), project_root, normalized_excludes
        ):
            continue
        for filename in files:
            file_path = Path(root) / filename
            if (
                filename.endswith(".py")
                and not is_path_excluded(file_path, project_root, normalized_excludes)
            ):
                return True
    return False


def _has_top_level_python_package(project_root: Path) -> bool:
    for child in project_root.iterdir():
        if not child.is_dir() or _is_ignored_dir(child.name):
            continue
        if (child / "__init__.py").is_file():
            return True
    return False


def discover_package_roots(
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
    packages: Iterable[str] | None = None,
) -> list[Path]:
    """Discover candidate package roots for flat, src, and monorepo layouts.

    ``packages`` is the already-resolved analysis scope (top-level names are
    taken from it). It is only used as a hint: when a top-level ``.py``
    module at the root is in scope (for example a root ``app.py`` next to a
    ``src/`` layout), the root itself is also a package root, even though
    it holds no package directory of its own. Callers that have not
    resolved a scope pass ``None`` and keep the previous behaviour.
    """
    resolved_root = project_root.resolve()
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)
    discovered: list[Path] = []
    seen: set[Path] = set()

    def add_candidate(path: Path) -> None:
        resolved = path.resolve()
        if resolved in seen:
            return
        if _has_python_files(
            resolved,
            project_root=resolved_root,
            exclude_patterns=normalized_excludes,
        ):
            seen.add(resolved)
            discovered.append(resolved)

    if _has_top_level_python_package(resolved_root):
        add_candidate(resolved_root)
    elif packages:
        # An in-scope top-level module file at the root (``app.py`` next to
        # a ``src/`` layout) makes the root a package root too, even when
        # the root has no package directory. The root ``architecture.py``
        # is the rules file, never a module, so it does not count.
        top_names = {
            name.split(".", 1)[0] for name in packages if isinstance(name, str) and name
        }
        try:
            top_level_files = sorted(resolved_root.glob("*.py"))
        except OSError:
            top_level_files = []
        if any(
            child.stem in top_names and child.name != "architecture.py"
            for child in top_level_files
        ):
            add_candidate(resolved_root)

    top_level_src = resolved_root / "src"
    if top_level_src.is_dir():
        add_candidate(top_level_src)

    # A ``lib/`` container (``packages = ["lib/myapp"]``) holds packages the
    # same way ``src/`` does: ``lib`` itself has no ``__init__.py``, so the
    # packages inside it are the top-level import names.
    top_level_lib = resolved_root / "lib"
    if top_level_lib.is_dir() and not (top_level_lib / "__init__.py").is_file():
        add_candidate(top_level_lib)

    for container_name in ("src", "lib"):
        for path in sorted(resolved_root.rglob(container_name)):
            if not path.is_dir():
                continue
            if path in {top_level_src, top_level_lib}:
                continue
            if container_name == "lib" and (path / "__init__.py").is_file():
                continue
            if _in_ignored_dir(path, resolved_root):
                continue
            if is_path_excluded(path, resolved_root, normalized_excludes):
                continue
            add_candidate(path)

    if discovered:
        return discovered
    return [resolved_root]


def resolve_module_file(
    module_name: str,
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
) -> Path | None:
    """Return the source file that defines a local module, if any.

    Tries each discovered package root for a matching leaf `.py` file or,
    for a package, `__init__.py`. Used by rules that need to
    point a violation at the file defining a module, rather than at one of
    the edges to or from it.
    """
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)
    parts = module_name.split(".")
    for package_root in discover_package_roots(project_root, exclude_patterns=normalized_excludes):
        base = package_root.joinpath(*parts)
        leaf_file = base.with_suffix(".py")
        if leaf_file.is_file():
            return leaf_file
        initializer = base / "__init__.py"
        if initializer.is_file():
            return initializer
    return None


def _is_scoped_module(module_name: str, packages: tuple[str, ...]) -> bool:
    return any(
        module_name == package or module_name.startswith(f"{package}.")
        for package in packages
    )


def _is_scoped_file(file_path: Path, root: Path, packages: tuple[str, ...]) -> bool:
    """Return whether a file lives under a top-level directory named in scope.

    Scope names usually match module names, but a monorepo can have package
    roots nested below directories like ``services/billing/src``: the module is
    ``acme.billing.api`` while the project directory is ``services``. Matching
    the first path segment keeps those files in scope instead of dropping them.
    """
    try:
        relative = file_path.relative_to(root)
    except ValueError:
        return False
    if not relative.parts:
        return False
    first = relative.parts[0]
    if first.endswith(".py"):
        first = first[:-3]
    return first in packages


def build_import_graph(
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
    packages: Iterable[str] | None = None,
    project_root_override: Path | None = None,
) -> nx.DiGraph:
    """Build a directed import graph for local Python modules under project_root.

    ``project_root`` is the analysis root (``src/`` for src layouts,
    otherwise the project root); most callers pass the project root itself.
    ``project_root_override`` is the true project root when the two differ:
    the root ``architecture.py`` (the rules file) is skipped by its path
    under the *project* root, never by name, so ``src/architecture.py`` and
    ``myapp/architecture.py`` stay real modules. Package roots are
    discovered from the project root, so an in-scope top-level module at
    the project root is found alongside the ``src/`` packages.
    """
    graph = nx.DiGraph()
    root = project_root.resolve()
    actual_project_root = (
        project_root_override.resolve() if project_root_override is not None else root
    )
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)
    # ``packages=None`` (no pre-resolved scope) resolves read the project
    # root's config; callers that pass a scope (every CLI command) resolve
    # it exactly once and never reach this.
    scope = (
        tuple(packages)
        if packages is not None
        else tuple(resolve_packages(actual_project_root))
    )
    package_roots = discover_package_roots(
        actual_project_root,
        exclude_patterns=normalized_excludes,
        packages=scope or None,
    )
    root_architecture = actual_project_root / "architecture.py"
    python_files: list[tuple[Path, Path]] = []
    collected: set[Path] = set()

    # Deepest package roots first: a file under both the project root and
    # ``src/`` (when both are package roots) takes its module name from the
    # deepest root containing it, and is collected only once.
    ordered_roots = sorted(package_roots, key=lambda path: len(path.parts), reverse=True)
    for package_root in ordered_roots:
        for file_path in sorted(package_root.rglob("*.py")):
            if file_path in collected:
                continue
            if file_path == root_architecture:
                continue
            if _in_ignored_dir(file_path, package_root):
                continue
            if is_path_excluded(file_path, root, normalized_excludes):
                continue
            if scope and not (
                _is_scoped_module(path_to_module(file_path, package_root), scope)
                or _is_scoped_file(file_path, actual_project_root, scope)
            ):
                continue
            collected.add(file_path)
            python_files.append((package_root, file_path))

    # Restore discovery order across roots (deepest-first above only
    # decided which root owns a shared file), keeping files sorted within
    # each root as before.
    root_order = {root_path: index for index, root_path in enumerate(package_roots)}
    python_files.sort(
        key=lambda item: (root_order[item[0]], item[1].as_posix())
    )

    local_modules: set[str] = set()
    for package_root, file_path in python_files:
        module_name = path_to_module(file_path, package_root)
        if module_name:
            local_modules.add(module_name)

    local_prefixes: set[str] = set()
    for module_name in local_modules:
        parts = module_name.split(".")
        for index in range(1, len(parts)):
            local_prefixes.add(".".join(parts[:index]))

    def is_local_module(module_name: str) -> bool:
        return module_name in local_modules or module_name in local_prefixes

    # A module whose top-level package is not one of the project's is
    # external (standard library or third-party). An unresolved name under a
    # local package, such as a typo in ``import myapp.missing``, is not.
    local_top_levels = {module_name.split(".", 1)[0] for module_name in local_modules}

    def is_external_module(module_name: str) -> bool:
        top_level = module_name.split(".", 1)[0]
        return top_level not in local_top_levels and top_level not in _NOT_DEPENDENCIES

    # Every import site of each edge, in source order.
    edge_sites: dict[tuple[str, str], list[dict[str, Any]]] = {}
    external_sites: dict[tuple[str, str], list[dict[str, Any]]] = {}
    # Absolute dotted names that resolved to nothing local, to find imports
    # written for a different import root (see ``MISROOTED_IMPORTS_KEY``).
    # Sites keep the raw path: resolving it is a system call on every import,
    # and only the rare name that matches a local module is ever reported.
    unresolved_names: dict[str, list[tuple[str, Path, int]]] = {}

    def note_unresolved(
        current_module: str, imported_module: str, *, line: int | None, file_path: Path
    ) -> None:
        if "." not in imported_module or is_local_module(imported_module):
            return
        if imported_module.split(".", 1)[0] in sys.stdlib_module_names:
            return
        unresolved_names.setdefault(imported_module, []).append(
            (current_module, file_path, line or 0)
        )

    def add_import_edge(
        current_module: str,
        imported_module: str,
        *,
        line: int | None,
        file_path: Path,
        kind: str,
        relative: bool = False,
    ) -> None:
        if not imported_module:
            return
        if is_local_module(imported_module):
            graph.add_node(imported_module)
            sites = edge_sites.setdefault((current_module, imported_module), [])
        elif not relative and is_external_module(imported_module):
            sites = external_sites.setdefault((current_module, imported_module), [])
            note_unresolved(current_module, imported_module, line=line, file_path=file_path)
        else:
            return
        site = {"file": str(file_path.resolve()), "line": line or 0, "kind": kind}
        # One statement can name the same target twice (``import a, a``);
        # record each statement once.
        if not any(
            existing["file"] == site["file"] and existing["line"] == site["line"]
            for existing in sites
        ):
            sites.append(site)

    rules_file = root / "architecture.py"
    for package_root, file_path in python_files:
        current_module = path_to_module(file_path, package_root)
        if not current_module:
            continue

        graph.add_node(current_module)

        tree = _parse_python_file(
            file_path,
            is_rules_file=(file_path.resolve() == rules_file),
            exclude_root=root,
        )

        for node, kind in _iter_import_nodes(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    add_import_edge(
                        current_module,
                        alias.name,
                        line=getattr(node, "lineno", 0),
                        file_path=file_path,
                        kind=kind,
                    )

            if isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    resolution_context = current_module
                    if file_path.name == "__init__.py":
                        resolution_context = f"{current_module}.__init__"
                    base_module = resolve_relative_import(
                        resolution_context,
                        node.module,
                        node.level,
                    )
                else:
                    base_module = node.module or ""

                # Resolve imported names as potential submodules first.
                # Example: `from simple_project import db` -> `simple_project.db`
                # Example: `from . import utils` -> `<current_pkg>.utils`
                # A name that does not resolve to a local submodule is loaded
                # from the base module itself, so the base module dependency
                # must be kept even when sibling names resolve to submodules.
                needs_base_module = False
                for alias in node.names:
                    if alias.name == "*":
                        needs_base_module = True
                        continue
                    candidate = f"{base_module}.{alias.name}" if base_module else alias.name
                    if candidate and is_local_module(candidate):
                        add_import_edge(
                            current_module,
                            candidate,
                            line=getattr(node, "lineno", 0),
                            file_path=file_path,
                            kind=kind,
                        )
                    else:
                        needs_base_module = True
                        if not node.level:
                            # ``from app import crud`` names ``app.crud``.
                            note_unresolved(
                                current_module,
                                candidate,
                                line=getattr(node, "lineno", 0),
                                file_path=file_path,
                            )

                # Add the base module dependency for names that are not local
                # submodules (or for star imports).
                if needs_base_module:
                    add_import_edge(
                        current_module,
                        base_module,
                        line=getattr(node, "lineno", 0),
                        file_path=file_path,
                        kind=kind,
                        relative=bool(node.level),
                    )

    for (source, target), sites in edge_sites.items():
        graph.add_edge(source, target, **_summarize_edge(sites))

    external: dict[str, dict[str, dict[str, Any]]] = {}
    for (source, target), sites in external_sites.items():
        external.setdefault(source, {})[target] = _summarize_edge(sites)
    graph.graph[EXTERNAL_IMPORTS_KEY] = external
    graph.graph[MISROOTED_IMPORTS_KEY] = _find_misrooted_imports(
        unresolved_names, python_files, local_modules | local_prefixes
    )

    return graph


def _find_misrooted_imports(
    unresolved_names: dict[str, list[tuple[str, Path, int]]],
    python_files: list[tuple[Path, Path]],
    local_names: set[str],
) -> dict[str, dict[str, Any]]:
    """Match unresolved imports to local modules known under a longer name.

    ``app.models`` matches the local ``backend.app.models`` because dropping
    the leading ``backend`` gives the imported name exactly, and ``backend/``
    is a plain folder, not a package: code can only reach ``app.models`` with
    ``backend/`` as its import root. When the dropped part *is* a regular
    package (``saleor/__init__.py``), ``saleor.graphql`` is a subpackage, and
    ``import graphql.error`` names something else (here the third-party
    ``graphql`` library), so it is not matched. Only dotted names are
    matched, and standard library names never reach here, so a local
    ``myapp/json.py`` next to ``import json`` is not mistaken for one.
    """
    if not unresolved_names:
        return {}
    module_roots: dict[str, Path] = {}
    for package_root, file_path in python_files:
        module_roots.setdefault(path_to_module(file_path, package_root).split(".", 1)[0], package_root)
    is_package_dir: dict[Path, bool] = {}

    def import_root_of(prefix: str) -> Path | None:
        package_root = module_roots.get(prefix.split(".", 1)[0])
        return package_root.joinpath(*prefix.split(".")) if package_root is not None else None

    by_suffix: dict[str, tuple[str, Path]] = {}
    for name in sorted(local_names):
        parts = name.split(".")
        for start in range(1, len(parts) - 1):
            suffix = ".".join(parts[start:])
            if suffix in by_suffix:
                continue
            import_root = import_root_of(".".join(parts[:start]))
            if import_root is None:
                continue
            if import_root not in is_package_dir:
                is_package_dir[import_root] = (import_root / "__init__.py").is_file()
            if not is_package_dir[import_root]:
                by_suffix[suffix] = (name, import_root)
    found: dict[str, dict[str, Any]] = {}
    for imported, sites in sorted(unresolved_names.items()):
        match = by_suffix.get(imported)
        if match is None:
            continue
        local, import_root = match
        found[imported] = {
            "local": local,
            "import_root": str(import_root),
            "sites": [
                {"module": module, "file": str(file_path.resolve()), "line": line}
                for module, file_path, line in sites
            ],
        }
    return found

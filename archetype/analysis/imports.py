"""Import parsing and dependency graph construction from Python source files."""

from __future__ import annotations

import ast
import os
import sys
import warnings
from collections import deque
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import networkx as nx

from archetype.analysis.ast_utils import read_source
from archetype.analysis.path_filters import (
    is_resolved_path_excluded,
    normalize_exclude_patterns,
)
from archetype.analysis.source_tree import (
    SourceFile,
    SourceTree,
    is_ignored_dir,
    scan_source_tree,
)
from archetype.config import _SCOPE_EXCLUDED_DIRS, resolve_packages

MODULE_FILES_KEY = "files"
"""Node attribute listing the source files of a module.

Rules that read source code use it, so they open exactly the files the graph
was built from, whatever the project's layout. It is a list because two
package roots can hold a module of the same name.
"""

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

_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)

# The fields that hold nested statements. An import is a statement, so
# expressions, which are most of a syntax tree, never need to be visited.
_BLOCK_FIELDS = ("body", "orelse", "finalbody", "handlers", "cases")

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
        for block in _BLOCK_FIELDS:
            children = getattr(node, block, None)
            # ``body`` of an expression node (a lambda) is not a list.
            if isinstance(children, list):
                for child in children:
                    stack.append((child, child_in_function, in_type_checking))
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
    if len(sites) == 1:
        site = sites[0]
        return {
            "file": site["file"],
            "line": site["line"],
            "kind": str(site.get("kind", IMPORT_KIND_RUNTIME)),
            "sites": sites,
        }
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


def module_files(graph: nx.DiGraph, module: str) -> list[Path]:
    """Return the files ``module`` was read from; empty for a namespace package."""
    return [Path(file) for file in graph.nodes[module].get(MODULE_FILES_KEY, ())]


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


def import_kinds_by_location(graph: nx.DiGraph, source: str) -> dict[tuple[Path, int], str]:
    """Return the kind of each import statement in ``source``, by file and line.

    Covers imports of local and external modules. When several imports share
    a line, the strongest kind wins.
    """
    imported = list(external_imports(graph).get(source, {}).values())
    if source in graph:
        imported.extend(data for _, _, data in graph.out_edges(source, data=True))
    sites_by_location: dict[tuple[Path, int], list[dict[str, Any]]] = {}
    for data in imported:
        for site in data.get("sites", ()):
            location = (Path(site["file"]), site["line"])
            sites_by_location.setdefault(location, []).append(site)
    return {location: _strongest_kind(sites) for location, sites in sites_by_location.items()}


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


# Reading releases the GIL and is about half the cost of a small file, so a few
# threads read ahead of the parser. Batches keep the hand-over cheap and limit
# how much source is held in memory at once.
_READER_THREADS = 4
_FILES_PER_BATCH = 32


def _read_batch(paths: list[str]) -> list[bytes | None]:
    """Read files; None stands for one that failed, for the caller to read again."""
    sources: list[bytes | None] = []
    for path in paths:
        try:
            with open(path, "rb") as handle:
                sources.append(handle.read())
        except OSError:
            sources.append(None)
    return sources


def _read_ahead(paths: list[str]) -> Iterator[bytes | None]:
    """Yield the content of each file in order, reading the next ones in threads."""
    batches = [
        paths[start : start + _FILES_PER_BATCH]
        for start in range(0, len(paths), _FILES_PER_BATCH)
    ]
    if len(batches) < 2:
        for batch in batches:
            yield from _read_batch(batch)
        return
    with ThreadPoolExecutor(_READER_THREADS, thread_name_prefix="archetype-read") as executor:
        ahead = 2 * _READER_THREADS
        pending = deque(executor.submit(_read_batch, batch) for batch in batches[:ahead])
        for batch in batches[ahead:]:
            yield from pending.popleft().result()
            pending.append(executor.submit(_read_batch, batch))
        while pending:
            yield from pending.popleft().result()


def _parse_python_file(
    file_path: Path,
    *,
    is_rules_file: bool = False,
    exclude_root: Path | None = None,
    source: bytes | None = None,
) -> ast.AST:
    """Read and parse a Python file, raising ImportGraphBuildError on failure.

    ``exclude_root`` is the folder exclude patterns are matched against; the
    error for a file that does not parse suggests excluding it from there.
    ``source`` is the file's content when it has already been read.
    """
    if source is None:
        try:
            source = read_source(file_path)
        except OSError as exc:
            raise ImportGraphBuildError(f"failed to read {file_path}: {exc}") from exc
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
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
    tree: SourceTree,
    exclude_patterns: tuple[str, ...],
) -> bool:
    """Return whether ``path`` holds a Python file that is not excluded."""
    files = tree.files_under(path)
    if files is None:
        # A linked package root can point outside the project.
        files = scan_source_tree(path).files
    if not exclude_patterns:
        return bool(files)
    excluded_directories: dict[str, bool] = {}
    for file in files:
        directory = os.path.dirname(file.real_path)
        if directory not in excluded_directories:
            excluded_directories[directory] = is_resolved_path_excluded(
                Path(directory), tree.root, exclude_patterns
            )
        if not excluded_directories[directory] and not is_resolved_path_excluded(
            Path(file.real_path), tree.root, exclude_patterns
        ):
            return True
    return False


def _has_top_level_python_package(project_root: Path) -> bool:
    for child in project_root.iterdir():
        if not child.is_dir() or is_ignored_dir(child.name):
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
    return _discover_package_roots(
        scan_source_tree(project_root),
        normalize_exclude_patterns(exclude_patterns),
        packages,
    )


def _discover_package_roots(
    tree: SourceTree,
    normalized_excludes: tuple[str, ...],
    packages: Iterable[str] | None,
) -> list[Path]:
    """``discover_package_roots()`` on a project that has already been walked."""
    resolved_root = tree.root
    discovered: list[Path] = []
    seen: set[Path] = set()

    def add_candidate(path: Path) -> None:
        resolved = path.resolve()
        if resolved in seen:
            return
        if _has_python_files(resolved, tree, normalized_excludes):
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
        containers = sorted(
            resolved_root.joinpath(*parts)
            for parts in tree.directories
            if os.path.normcase(parts[-1]) == container_name
        )
        for path in containers:
            if path in {top_level_src, top_level_lib}:
                continue
            if container_name == "lib" and (path / "__init__.py").is_file():
                continue
            if is_resolved_path_excluded(path.resolve(), resolved_root, normalized_excludes):
                continue
            add_candidate(path)

    if discovered:
        return discovered
    return [resolved_root]


def unanalyzed_packages(
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
    packages: Iterable[str] | None = None,
) -> list[str]:
    """Return in-scope packages (project-relative paths) no package root contains.

    When a repository has a ``src/`` or ``lib/`` folder somewhere, modules are
    only read from there. A package elsewhere, such as ``backend/app`` beside
    ``tools/src``, is not in the graph, so rules pass without checking it.
    Tests, docs, examples and scripts are never reported.
    """
    tree = scan_source_tree(project_root)
    excludes = normalize_exclude_patterns(exclude_patterns)
    scope = tuple(packages or ())
    package_roots = _discover_package_roots(tree, excludes, scope or None)
    if tree.root in package_roots:
        return []
    found = {
        file.parts[:-1]
        for file in tree.files
        if file.parts[-1] == "__init__.py"
        and len(file.parts) > 1
        and not any(part in _SCOPE_EXCLUDED_DIRS for part in file.parts)
        and not is_resolved_path_excluded(Path(file.real_path), tree.root, excludes)
        and not any(Path(file.path).is_relative_to(root) for root in package_roots)
    }
    return sorted(
        "/".join(parts)
        for parts in found
        # Name the outermost package only.
        if not any(parts[:depth] in found for depth in range(1, len(parts)))
        and (not scope or parts[0] in scope or parts[-1] in scope)
    )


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


def _is_scoped_file(path: str, root: Path, packages: tuple[str, ...]) -> bool:
    """Return whether a file lives under a top-level directory named in scope.

    Scope names usually match module names, but a monorepo can have package
    roots nested below directories like ``services/billing/src``: the module is
    ``acme.billing.api`` while the project directory is ``services``. Matching
    the first path segment keeps those files in scope instead of dropping them.
    """
    try:
        relative = Path(path).relative_to(root)
    except ValueError:
        return False
    if not relative.parts:
        return False
    first = relative.parts[0]
    if first.endswith(".py"):
        first = first[:-3]
    return first in packages


def _module_name(parts: tuple[str, ...]) -> str:
    """``path_to_module()`` for the path segments of a file below its package root."""
    if parts[-1] == "__init__.py":
        return ".".join(parts[:-1])
    return ".".join((*parts[:-1], parts[-1][: -len(".py")]))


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
    the project root is found alongside the ``src/`` packages, and exclude
    patterns are matched against paths relative to the project root.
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
    tree = scan_source_tree(actual_project_root)
    package_roots = _discover_package_roots(tree, normalized_excludes, scope or None)
    root_architecture = os.path.normcase(actual_project_root / "architecture.py")
    # The package root, module name and file of every module, in graph order.
    modules: list[tuple[Path, str, SourceFile]] = []
    collected: set[str] = set()

    # Deepest package roots first: a file under both the project root and
    # ``src/`` (when both are package roots) takes its module name from the
    # deepest root containing it, and is collected only once.
    ordered_roots = sorted(package_roots, key=lambda path: len(path.parts), reverse=True)
    for package_root in ordered_roots:
        files = tree.files_under(package_root)
        if files is None:
            files = scan_source_tree(package_root).files
        for source_file in files:
            if source_file.path in collected:
                continue
            if os.path.normcase(source_file.path) == root_architecture:
                continue
            if normalized_excludes and is_resolved_path_excluded(
                Path(source_file.real_path), actual_project_root, normalized_excludes
            ):
                continue
            module_name = _module_name(source_file.parts)
            if scope and not (
                _is_scoped_module(module_name, scope)
                or _is_scoped_file(source_file.path, actual_project_root, scope)
            ):
                continue
            collected.add(source_file.path)
            modules.append((package_root, module_name, source_file))

    # Restore discovery order across roots (deepest-first above only
    # decided which root owns a shared file), with files sorted within
    # each root.
    root_order = {root_path: index for index, root_path in enumerate(package_roots)}
    modules.sort(key=lambda item: (root_order[item[0]], item[2].path.replace(os.sep, "/")))

    local_names = {module_name for _, module_name, _ in modules if module_name}
    # A module whose top-level package is not one of the project's is
    # external (standard library or third-party). An unresolved name under a
    # local package, such as a typo in ``import myapp.missing``, is not.
    local_top_levels = {module_name.split(".", 1)[0] for module_name in local_names}
    # The packages above each module are local too, with or without an
    # ``__init__.py`` of their own.
    for module_name in list(local_names):
        parent = module_name.rpartition(".")[0]
        while parent and parent not in local_names:
            local_names.add(parent)
            parent = parent.rpartition(".")[0]

    def is_local_module(module_name: str) -> bool:
        return module_name in local_names

    def is_external_module(module_name: str) -> bool:
        top_level = module_name.split(".", 1)[0]
        return top_level not in local_top_levels and top_level not in _NOT_DEPENDENCIES

    # Every import site of each edge, in source order.
    edge_sites: dict[tuple[str, str], list[dict[str, Any]]] = {}
    external_sites: dict[tuple[str, str], list[dict[str, Any]]] = {}
    # Absolute dotted names that resolved to nothing local, to find imports
    # written for a different import root (see ``MISROOTED_IMPORTS_KEY``).
    unresolved_names: dict[str, list[tuple[str, str, int]]] = {}

    def note_unresolved(
        current_module: str, imported_module: str, *, line: int, file: str
    ) -> None:
        if "." not in imported_module or is_local_module(imported_module):
            return
        if imported_module.split(".", 1)[0] in sys.stdlib_module_names:
            return
        unresolved_names.setdefault(imported_module, []).append(
            (current_module, file, line)
        )

    def add_import_edge(
        current_module: str,
        imported_module: str,
        *,
        line: int,
        file: str,
        kind: str,
        relative: bool = False,
    ) -> None:
        if not imported_module:
            return
        if is_local_module(imported_module):
            if imported_module not in graph:
                graph.add_node(imported_module)
            sites = edge_sites.setdefault((current_module, imported_module), [])
        elif not relative and is_external_module(imported_module):
            sites = external_sites.setdefault((current_module, imported_module), [])
            note_unresolved(current_module, imported_module, line=line, file=file)
        else:
            return
        # One statement can name the same target twice (``import a, a``);
        # record each statement once. Statements arrive in source order, so a
        # repeat can only follow its first mention directly.
        if sites and sites[-1]["line"] == line and sites[-1]["file"] == file:
            return
        sites.append({"file": file, "line": line, "kind": kind})

    rules_file = os.path.normcase(root / "architecture.py")
    sources = _read_ahead([source_file.path for _, _, source_file in modules])
    for (_, current_module, source_file), content in zip(modules, sources, strict=True):
        if not current_module:
            continue

        file = source_file.real_path
        graph.add_node(current_module)
        graph.nodes[current_module].setdefault(MODULE_FILES_KEY, []).append(file)
        syntax_tree = _parse_python_file(
            Path(source_file.path),
            is_rules_file=(os.path.normcase(file) == rules_file),
            exclude_root=actual_project_root,
            source=content,
        )

        for node, kind in _iter_import_nodes(syntax_tree):
            line = node.lineno
            if isinstance(node, ast.Import):
                for alias in node.names:
                    add_import_edge(current_module, alias.name, line=line, file=file, kind=kind)
                continue

            if node.level:
                resolution_context = current_module
                if source_file.parts[-1] == "__init__.py":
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
                if is_local_module(candidate):
                    add_import_edge(current_module, candidate, line=line, file=file, kind=kind)
                else:
                    needs_base_module = True
                    if not node.level:
                        # ``from app import crud`` names ``app.crud``.
                        note_unresolved(current_module, candidate, line=line, file=file)

            # Add the base module dependency for names that are not local
            # submodules (or for star imports).
            if needs_base_module:
                add_import_edge(
                    current_module,
                    base_module,
                    line=line,
                    file=file,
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
        unresolved_names, modules, local_names
    )

    return graph


def _find_misrooted_imports(
    unresolved_names: dict[str, list[tuple[str, str, int]]],
    modules: list[tuple[Path, str, SourceFile]],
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
    module_roots: dict[str, list[Path]] = {}
    for package_root, module_name, _ in modules:
        roots = module_roots.setdefault(module_name.split(".", 1)[0], [])
        if package_root not in roots:
            roots.append(package_root)
    is_package_dir: dict[Path, bool] = {}

    def import_roots_of(prefix: str) -> list[Path]:
        return [
            root.joinpath(*prefix.split("."))
            for root in module_roots.get(prefix.split(".", 1)[0], [])
        ]

    by_suffix: dict[str, tuple[str, Path]] = {}
    for name in sorted(local_names):
        parts = name.split(".")
        for start in range(1, len(parts) - 1):
            suffix = ".".join(parts[start:])
            if suffix not in unresolved_names or suffix in by_suffix:
                continue
            candidates = import_roots_of(".".join(parts[:start]))
            if not candidates:
                continue
            is_package = False
            for candidate in candidates:
                if candidate not in is_package_dir:
                    is_package_dir[candidate] = (candidate / "__init__.py").is_file()
                if is_package_dir[candidate]:
                    is_package = True
                    break
            if is_package:
                continue
            import_root = next(
                (candidate for candidate in candidates if candidate.is_dir()), candidates[0]
            )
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
                {"module": module, "file": file, "line": line}
                for module, file, line in sites
            ],
        }
    return found

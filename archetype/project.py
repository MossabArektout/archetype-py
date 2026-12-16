"""A loaded project: its import graph plus the paths needed to interpret it.

``Project`` is the unit everything else works on. Rules read the project
that is *active* for the code running them, which is tracked per thread and
per async task (a :class:`contextvars.ContextVar`) rather than in module
globals, so two projects can be checked in the same program without
interfering with each other.

``load_project()`` (the long-standing entry point used by the CLI and by
older scripts) still sets a process-wide *default* project; an active
project set with :func:`using_project` takes precedence over it.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

from archetype.analysis.cache import (
    compute_file_signatures,
    ensure_gitignore_entry,
    is_cache_valid,
    load_cached_graph,
    save_cached_graph,
)
from archetype.analysis.imports import (
    IMPORT_KIND_RUNTIME,
    build_import_graph,
    edge_import_sites,
    external_import_sites,
    external_imports,
    resolve_module_file,
    without_type_checking_imports,
)
from archetype.analysis.models import ImportSite
from archetype.analysis.path_filters import normalize_exclude_patterns
from archetype.analysis.pattern import (
    _record_unmatched_pattern,
    find_matching_nodes,
    validate_pattern,
)
from archetype.config import resolve_packages


@dataclass(eq=False)
class Project:
    """One analyzed Python project.

    Attributes:
        graph: Directed import graph. Nodes are dotted module names; an edge
            ``a -> b`` means module ``a`` imports module ``b``. Each edge
            carries ``sites`` (every import statement, see
            :meth:`import_sites`), ``kind`` (the strongest kind among them)
            and ``file``/``line`` (the first site of that kind). Imports
            under ``if TYPE_CHECKING:`` are left out unless the project was
            loaded with ``include_type_checking=True``. Only the project's
            own modules are nodes; standard library and third-party imports
            are listed by :meth:`external_imports_of`.
        root: Directory modules are resolved from (``src/`` for src layouts,
            otherwise the project root).
        project_root: The project's top-level directory.
        exclude_patterns: Normalized path exclusion patterns used while
            building the graph.
    """

    graph: nx.DiGraph[str]
    root: Path
    project_root: Path
    exclude_patterns: tuple[str, ...] = ()

    @classmethod
    def load(
        cls,
        path: str | Path = ".",
        *,
        src_root: str | Path | None = None,
        use_cache: bool = True,
        exclude: tuple[str, ...] | list[str] | None = None,
        include_type_checking: bool = False,
        packages: list[str] | None = None,
    ) -> Project:
        """Build (or read from cache) the import graph of the project at ``path``.

        Imports under ``if TYPE_CHECKING:`` never run, so by default they are
        not part of the graph rules check. Pass ``include_type_checking=True``
        to treat them like any other import.

        This does not change which project is active; pass the result to
        :func:`using_project` or :func:`archetype.run` to check rules against it.
        """
        project_root = Path(path).resolve()
        analysis_root = Path(src_root).resolve() if src_root is not None else project_root
        excludes = normalize_exclude_patterns(exclude)
        if packages is None:
            packages = resolve_packages(project_root)
        # Only a distinct analysis root (a ``src/`` layout) needs the true
        # project root forwarded; flat loads keep the exact call shape
        # existing ``build_import_graph`` wrappers were written against.
        build_kwargs: dict[str, object] = (
            {"project_root_override": project_root} if analysis_root != project_root else {}
        )

        if not use_cache:
            graph = build_import_graph(
                analysis_root,
                exclude_patterns=excludes,
                packages=packages,
                **build_kwargs,  # type: ignore[arg-type]
            )
        else:
            current_signatures = compute_file_signatures(
                project_root, exclude_patterns=excludes, packages=packages
            )
            cached_graph, cached_signatures = load_cached_graph(project_root)
            if cached_graph is not None and is_cache_valid(cached_signatures, current_signatures):
                graph = cached_graph
            else:
                graph = build_import_graph(
                    analysis_root,
                    exclude_patterns=excludes,
                    packages=packages,
                    **build_kwargs,  # type: ignore[arg-type]
                )
                save_cached_graph(project_root, graph, current_signatures)
                ensure_gitignore_entry(project_root)

        if not include_type_checking:
            graph = without_type_checking_imports(graph)

        return cls(
            graph=graph,
            root=analysis_root,
            project_root=project_root,
            exclude_patterns=excludes,
        )

    def modules(self, pattern: str = "**") -> list[str]:
        """Return the sorted module names matching ``pattern``.

        Uses the same pattern syntax as ``imports()`` and the built-in rules.
        Inside a rule, a pattern that matches nothing is recorded as a
        diagnostic, so the rule is reported as a warning instead of passing
        silently (the same as the built-in rules).
        """
        validate_pattern(pattern)
        nodes = list(self.graph.nodes)
        matched = sorted(find_matching_nodes(pattern, nodes))
        if not matched:
            _record_unmatched_pattern(pattern, nodes, role="Module")
        return matched

    def imports_of(self, module: str) -> list[str]:
        """Return the sorted modules that ``module`` imports directly."""
        if module not in self.graph:
            return []
        return sorted(self.graph.successors(module))

    def external_imports_of(self, module: str) -> list[str]:
        """Return the sorted standard library and third-party modules ``module`` imports.

        These are not nodes of :attr:`graph`. Each name is the module as
        written in the import, such as ``sqlalchemy.orm`` for
        ``from sqlalchemy.orm import Session``.
        """
        return sorted(external_imports(self.graph).get(module, {}))

    def importers_of(self, module: str) -> list[str]:
        """Return the sorted modules that import ``module`` directly."""
        if module not in self.graph:
            return []
        return sorted(self.graph.predecessors(module))

    def import_location(self, source: str, target: str) -> tuple[Path, int]:
        """Return the ``(file, line)`` of the import from ``source`` to ``target``.

        Falls back to ``(Path("<unknown>"), 0)`` when the edge has no
        recorded location. Line ``0`` means "the whole file".
        """
        edge_data = self.graph.get_edge_data(source, target, default={})
        file_attr = edge_data.get("file")
        file_path = Path(str(file_attr)) if file_attr else Path("<unknown>")
        try:
            line = int(edge_data.get("line") or 0)
        except (TypeError, ValueError):
            line = 0
        return file_path, line

    def import_sites(self, source: str, target: str) -> list[ImportSite]:
        """Return every import statement through which ``source`` imports ``target``.

        Sites are in source order, and each has a ``kind``: ``"runtime"``,
        ``"lazy"`` (inside a function) or ``"type_checking"``. ``target`` can
        be a local module or one listed by :meth:`external_imports_of`.
        Returns an empty list when ``source`` does not import ``target``.
        """
        sites: list[ImportSite] = []
        raw_sites = edge_import_sites(self.graph, source, target) or external_import_sites(
            self.graph, source, target
        )
        for site in raw_sites:
            file_attr = site.get("file")
            try:
                line = int(site.get("line") or 0)
            except (TypeError, ValueError):
                line = 0
            sites.append(
                ImportSite(
                    file=Path(str(file_attr)) if file_attr else Path("<unknown>"),
                    line=line,
                    kind=str(site.get("kind") or IMPORT_KIND_RUNTIME),
                )
            )
        return sites

    def module_file(self, module: str) -> Path | None:
        """Return the source file that defines ``module``, if it is local."""
        # Discover from the project root so modules defined there (for
        # example a top-level ``app.py`` beside a ``src/`` layout) resolve
        # as well as modules under the analysis root.
        search_root = self.project_root or self.root
        return resolve_module_file(
            module, search_root, exclude_patterns=self.exclude_patterns
        )


_active_project: contextvars.ContextVar[Project | None] = contextvars.ContextVar(
    "archetype_active_project", default=None
)
_default_project: Project | None = None


def get_current_project() -> Project | None:
    """Return the project rules currently run against, or None if none is loaded."""
    active = _active_project.get()
    if active is not None:
        return active
    return _default_project


def set_default_project(project: Project | None) -> None:
    """Set the process-wide fallback project (what ``load_project()`` does)."""
    global _default_project
    _default_project = project


@contextmanager
def using_project(project: Project) -> Iterator[Project]:
    """Make ``project`` the active project for code run inside the block.

    The setting is local to the current thread or async task, so concurrent
    checks of different projects do not see each other's graphs.
    """
    token = _active_project.set(project)
    try:
        yield project
    finally:
        _active_project.reset(token)

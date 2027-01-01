"""How much of a project's own imports the import graph actually resolved.

Rules only see imports that resolve to a module of the project. When the
code imports from a different root than the one archetype analyzes (running
from a repository root whose code lives in ``backend/``, say), its own
imports resolve to nothing and every rule passes without checking them.
This module turns the misrooted imports recorded on the graph into a verdict
and a message that says what was analyzed, what was missed, and how to fix it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

from archetype.analysis.imports import (
    ImportGraphBuildError,
    edge_import_sites,
    misrooted_imports,
    module_files,
)

_EXAMPLES_SHOWN = 3


@dataclass(frozen=True)
class MissedImport:
    """One import statement that names a project module under a shorter name."""

    file: str
    line: int
    imported: str
    local: str


@dataclass(frozen=True)
class DuplicateModule:
    """A module name that files under several package roots share."""

    name: str
    files: tuple[Path, ...]
    roots: tuple[Path, ...]
    """The package roots of ``files``, such as ``services/a/src``."""


@dataclass(frozen=True)
class ScopeCoverage:
    """Resolved versus misrooted imports of the project's own modules."""

    resolved: int
    """Imports between two modules of the project (graph edges)."""
    missed: int
    """Distinct (importing module, imported name) pairs that did not resolve."""
    import_roots: tuple[tuple[str, int], ...]
    """Directories the missed imports are written against, most used first."""
    examples: tuple[MissedImport, ...]
    duplicates: tuple[DuplicateModule, ...] = ()
    """Modules merged into one because they have the same name."""

    @property
    def is_complete(self) -> bool:
        return self.missed == 0

    @property
    def is_blocking(self) -> bool:
        """Half or more of the project's own imports are invisible to rules.

        Below that, the analysis still covers most of the project (a vendored
        or ``sys.path``-patched subtree, for example), so it is a warning.
        """
        return self.missed > 0 and self.missed >= self.resolved


def _package_root(module: str, file: Path) -> Path:
    """Return the directory that ``module`` is imported from when ``file`` defines it."""
    depth = module.count(".") + (1 if file.name == "__init__.py" else 0)
    return file.parents[min(depth, len(file.parents) - 1)]


def duplicate_modules(graph: nx.DiGraph) -> tuple[DuplicateModule, ...]:
    """Return the modules whose node merges the imports of unrelated files.

    The graph has one node per module name, so ``common.x`` of two services
    is one node with the imports of both, which can form a cycle that is in
    neither service.

    A package split across folders on purpose repeats only ``__init__.py``,
    and at most one of its folders puts code of the project in it. Such a
    package is not reported; one whose ``__init__.py`` files import project
    modules in several folders is.
    """
    duplicates: list[DuplicateModule] = []
    initializers: dict[str, list[DuplicateModule]] = {}
    importing_roots: dict[str, set[Path]] = {}
    for name in graph.nodes:
        files = tuple(sorted(set(module_files(graph, name))))
        if len(files) < 2:
            continue
        roots = tuple(sorted({_package_root(name, file) for file in files}))
        if len(roots) < 2:
            continue
        duplicate = DuplicateModule(name=name, files=files, roots=roots)
        if any(file.name != "__init__.py" for file in files):
            duplicates.append(duplicate)
            continue
        package = name.split(".", 1)[0]
        initializers.setdefault(package, []).append(duplicate)
        importing_roots.setdefault(package, set()).update(
            _package_root(name, Path(str(site["file"])))
            for target in graph.successors(name)
            for site in edge_import_sites(graph, name, target)
        )
    for package, found in initializers.items():
        if len(importing_roots[package]) > 1:
            duplicates.extend(found)
    return tuple(sorted(duplicates, key=lambda item: item.name))


def scope_coverage(graph: nx.DiGraph) -> ScopeCoverage:
    """Summarize which of the project's own imports the graph resolved."""
    table = misrooted_imports(graph)
    pairs: set[tuple[str, str]] = set()
    roots: Counter[str] = Counter()
    examples: list[MissedImport] = []
    for imported, data in table.items():
        for site in data.get("sites", []):
            pair = (str(site.get("module")), imported)
            if pair in pairs:
                continue
            pairs.add(pair)
            if data.get("import_root"):
                roots[str(data["import_root"])] += 1
            examples.append(
                MissedImport(
                    file=str(site.get("file")),
                    line=int(site.get("line") or 0),
                    imported=imported,
                    local=str(data.get("local")),
                )
            )
    examples.sort(key=lambda item: (item.file, item.line, item.imported))
    return ScopeCoverage(
        resolved=graph.number_of_edges(),
        missed=len(pairs),
        import_roots=tuple(roots.most_common()),
        examples=tuple(examples[:_EXAMPLES_SHOWN]),
        duplicates=duplicate_modules(graph),
    )


def _display_path(path: str, project_root: Path) -> str:
    try:
        relative = Path(path).resolve().relative_to(project_root.resolve())
    except ValueError:
        return Path(path).as_posix()
    return relative.as_posix() or "."


def format_scope_coverage(coverage: ScopeCoverage, project_root: Path) -> list[str]:
    """Describe an incomplete analysis: what was missed and how to fix it.

    The first line is the headline; the caller prefixes it with ``Error:`` or
    ``Warning:``.
    """
    one = coverage.missed == 1
    lines = [
        f"{coverage.missed} {'import' if one else 'imports'} of the project's own modules "
        f"did not resolve, so no rule checks {'it' if one else 'them'} "
        f"(archetype resolved {coverage.resolved} other internal "
        f"{'import' if coverage.resolved == 1 else 'imports'}).",
    ]
    for example in coverage.examples:
        lines.append(
            f"  {_display_path(example.file, project_root)}:{example.line} imports "
            f"{example.imported}, which archetype calls {example.local}"
        )
    if coverage.missed > len(coverage.examples):
        lines.append(f"  ... and {coverage.missed - len(coverage.examples)} more")
    if coverage.import_roots:
        root = _display_path(coverage.import_roots[0][0], project_root)
        lines.append(
            f"The code imports its modules from {root}/, but archetype is analyzing "
            f"{_display_path(str(project_root), project_root)} as the import root."
        )
        lines.append(
            f"Fix: run archetype on that folder (archetype check {root}), with "
            f"architecture.py and any archetype.toml inside it. "
            f"See https://archetype-py.com/monorepo/"
        )
    lines.append(
        "If those files are not part of this project (vendored code, for example), "
        "leave them out with --exclude or `exclude` in archetype.toml."
    )
    return lines


def format_duplicate_modules(
    duplicates: tuple[DuplicateModule, ...], project_root: Path
) -> list[str]:
    """Describe the modules ``duplicate_modules()`` found and how to separate them.

    The first line is the headline; the caller prefixes it with ``Warning:``.
    """
    one = len(duplicates) == 1
    lines = [
        f"{len(duplicates)} module {'name is' if one else 'names are'} used in more than one "
        "folder. Archetype treats files with the same module name as one module and combines "
        "their imports, so it can report cycles and other violations that are in none of them.",
    ]
    for duplicate in duplicates[:_EXAMPLES_SHOWN]:
        files = [_display_path(str(file), project_root) for file in duplicate.files]
        shown = ", ".join(files[:_EXAMPLES_SHOWN])
        if len(files) > _EXAMPLES_SHOWN:
            shown += f" and {len(files) - _EXAMPLES_SHOWN} more"
        lines.append(f"  {duplicate.name}: {shown}")
    if len(duplicates) > _EXAMPLES_SHOWN:
        lines.append(f"  ... and {len(duplicates) - _EXAMPLES_SHOWN} more")

    # ``services/a/src`` is checked by running archetype on ``services/a``.
    projects = {
        root.parent if root.name in {"src", "lib"} else root
        for duplicate in duplicates
        for root in duplicate.roots
    }
    if project_root.resolve() not in projects:
        example = _display_path(str(min(projects)), project_root)
        argument = f'"{example}"' if " " in example else example
        lines.append(
            f"Fix: check each project separately (archetype check {argument}), with its own "
            "architecture.py. See https://archetype-py.com/monorepo/"
        )
    lines.append(
        "If one of the copies is not part of this project, leave it out with --exclude or "
        "`exclude` in archetype.toml."
    )
    return lines


class IncompleteAnalysisError(ImportGraphBuildError):
    """Half or more of the project's own imports did not resolve: see ``ScopeCoverage``."""


def require_modules(graph: nx.DiGraph, project_root: Path, packages: list[str]) -> None:
    """Raise ``ImportGraphBuildError`` when no module was found, so no rule can check anything."""
    if graph.number_of_nodes():
        return
    message = f"no Python modules found under {project_root}, so there is nothing to check."
    if packages:
        message += (
            f" Archetype looked for: {', '.join(packages)}. If your code has another name, "
            "set `packages` in archetype.toml or [tool.archetype]."
        )
    raise ImportGraphBuildError(message)


def format_unanalyzed_packages(names: list[str]) -> str:
    """Describe the packages ``unanalyzed_packages()`` found."""
    shown = ", ".join(names[:_EXAMPLES_SHOWN])
    if len(names) > _EXAMPLES_SHOWN:
        shown += f" and {len(names) - _EXAMPLES_SHOWN} more"
    return (
        f"Not analyzed, so no rule checks: {shown}. In this project, modules are only read "
        "from its src/ and lib/ folders. Run archetype on the folder that contains the "
        "package, or leave it out with --exclude or `exclude` in archetype.toml."
    )


def require_scope_coverage(graph: nx.DiGraph, project_root: Path) -> ScopeCoverage:
    """Raise ``IncompleteAnalysisError`` when rules would miss most of the project.

    Commands that write or verify rules (``init --infer``, ``add``,
    ``migrate``) call this so they never report rules as passing on an
    analysis that saw almost none of the code.
    """
    coverage = scope_coverage(graph)
    if coverage.is_blocking:
        raise IncompleteAnalysisError(
            "\n".join(format_scope_coverage(coverage, project_root))
        )
    return coverage

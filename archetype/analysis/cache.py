"""Cache helpers for persisting and reusing built import graphs."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tomllib
from collections.abc import Iterable
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

import networkx as nx

from archetype.analysis.files import write_atomically
from archetype.analysis.imports import (
    EXTERNAL_IMPORTS_KEY,
    IMPORT_KINDS,
    MISROOTED_IMPORTS_KEY,
    MODULE_FILES_KEY,
)
from archetype.analysis.path_filters import (
    is_resolved_path_excluded,
    normalize_exclude_patterns,
)
from archetype.analysis.source_tree import scan_source_tree

# Bump when the shape of the cached graph changes, so caches written by an
# older version are rebuilt instead of reused.
GRAPH_FORMAT_VERSION = 5
_GRAPH_FORMAT_KEY = "__archetype_graph_format__"
_ANALYZER_VERSION_KEY = "__archetype_version__"
_DISTRIBUTION_NAME = "archetype-py"

_Signatures = dict[str, float | str | None]


def _analyzer_version() -> str | None:
    module_path = Path(__file__).resolve()
    pyproject = module_path.parents[2] / "pyproject.toml"
    # Editable and source imports can shadow an installed distribution.
    try:
        with pyproject.open("rb") as stream:
            project = tomllib.load(stream).get("project")
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        return None
    else:
        if isinstance(project, dict) and project.get("name") == _DISTRIBUTION_NAME:
            return _version_string(project.get("version"))

    try:
        installed = distribution(_DISTRIBUTION_NAME)
        installed_path = installed.locate_file("archetype/analysis/cache.py")
        if Path(str(installed_path)).resolve() == module_path:
            return _version_string(installed.version)
    except (PackageNotFoundError, KeyError, OSError, TypeError, ValueError):
        # Missing or unreadable metadata can fail before a version is returned.
        pass
    return None


def _version_string(value: object) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


CACHE_DIR_NAME = ".archetype_cache"
CACHE_DIR_ENV = "ARCHETYPE_CACHE_DIR"
_CACHE_FILE_NAME = "graph.json"
# The JSON layout is independent of the graph semantics and analyzer version.
_CACHE_JSON_VERSION = 1
_CACHE_GITIGNORE = "# Created by archetype automatically.\n*\n"
# https://bford.info/cachedir/ : backup and archiving tools skip a tagged directory.
_CACHEDIR_TAG = (
    "Signature: 8a477f597d28d172789f06886806bc55\n"
    "# This file is a cache directory tag created by archetype.\n"
    "# For information about cache directory tags, see https://bford.info/cachedir/\n"
)
# Every file archetype puts in a cache directory: ``graph.pickle`` comes from
# development versions before 0.8, a ``.tmp`` file from a write that was killed.
_OWN_FILE = re.compile(
    r"graph\.json|graph\.pickle|\.gitignore|CACHEDIR\.TAG|\.graph\.json\.[0-9a-f]+\.tmp"
)


class CacheClearError(Exception):
    """The cache directory was not deleted; the message says why."""


def get_cache_dir(project_root: Path) -> Path:
    """Return the directory archetype keeps the cache of a project in.

    That is ``.archetype_cache/`` in the project, or a folder of the project's
    own inside ``ARCHETYPE_CACHE_DIR`` when that is set. Projects can then share
    one location, and archetype never writes its ``.gitignore`` (``*``) into a
    folder the user picked. A relative location starts from the project.
    """
    root = project_root.resolve()
    location = os.environ.get(CACHE_DIR_ENV, "").strip()
    if not location:
        return root / CACHE_DIR_NAME
    digest = hashlib.blake2b(os.path.normcase(root).encode("utf-8", "surrogatepass"), digest_size=6)
    base = os.path.abspath(root / os.path.expanduser(location))
    return Path(base) / f"{root.name[:40]}-{digest.hexdigest()}"


def get_cache_path(project_root: Path) -> Path:
    """Return the cache file path for a project."""
    return get_cache_dir(project_root) / _CACHE_FILE_NAME


def _prepare_cache_dir(cache_dir: Path) -> None:
    """Create the cache directory so that it ignores itself.

    The directory carries its own ``.gitignore`` (``*``) and a ``CACHEDIR.TAG``,
    as pytest, mypy and ruff do, so nothing in the project, its ``.gitignore``
    included, is ever written. Archetype 0.7 and earlier kept the cache in a
    single *file* of the same name; that file is only ever archetype's own
    cache, so it is replaced.
    """
    if cache_dir.name == CACHE_DIR_NAME and cache_dir.is_file():
        cache_dir.unlink()
    cache_dir.mkdir(parents=True, exist_ok=True)
    gitignore = cache_dir / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(_CACHE_GITIGNORE, encoding="utf-8")
    tag = cache_dir / "CACHEDIR.TAG"
    if not tag.exists():
        tag.write_text(_CACHEDIR_TAG, encoding="utf-8")


def _is_link(path: Path) -> bool:
    """Whether ``path`` itself is a symbolic link or a Windows junction."""
    unlinked = os.path.join(os.path.realpath(path.parent), path.name)
    return os.path.normcase(os.path.realpath(path)) != os.path.normcase(unlinked)


def clear_cache(project_root: Path) -> bool:
    """Delete a project's cache directory; return False when there is none.

    Only a directory archetype created is deleted: it must carry archetype's
    ``CACHEDIR.TAG`` and hold nothing but archetype's own files. Otherwise
    nothing is deleted and :class:`CacheClearError` is raised. Files are removed
    one by one, never recursively, so a file added meanwhile is kept too.
    """
    cache_dir = get_cache_dir(project_root)
    try:
        if not os.path.lexists(cache_dir):
            return False
        if _is_link(cache_dir) or not cache_dir.is_dir():
            raise CacheClearError(f"{cache_dir} is not a folder archetype created.")
        tag = cache_dir / "CACHEDIR.TAG"
        if not tag.is_file() or tag.read_text(encoding="utf-8", errors="replace") != _CACHEDIR_TAG:
            raise CacheClearError(
                f"{cache_dir} does not have archetype's CACHEDIR.TAG, "
                "so archetype may not have created it."
            )
        entries = sorted(cache_dir.iterdir())
        foreign = [
            entry.name
            for entry in entries
            if not _OWN_FILE.fullmatch(entry.name) or entry.is_symlink() or not entry.is_file()
        ]
        if foreign:
            shown = ", ".join(foreign[:3]) + (", ..." if len(foreign) > 3 else "")
            raise CacheClearError(f"{cache_dir} holds files archetype did not create: {shown}.")
        # The tag goes last, so an interrupted clear can be run again.
        for entry in entries:
            if entry != tag:
                entry.unlink(missing_ok=True)
        tag.unlink(missing_ok=True)
        cache_dir.rmdir()
    except OSError as exc:
        raise CacheClearError(f"could not delete {cache_dir}: {exc}") from exc
    return True


def _content_signature(file_path: Path) -> str:
    """The file's digest and mtime, so a rewrite the timestamp cannot show still invalidates the cache.

    A file rewritten inside one mtime tick, or restored by a tool that keeps the
    mtime, looks unchanged to a timestamp alone and would leave a stale graph
    accepted as valid; an import swapped for another of the same length is
    exactly that. The mtime stays in the signature so that touching a file still
    rebuilds, as it always has.
    """
    stat = file_path.stat()
    try:
        digest = hashlib.blake2b(file_path.read_bytes(), digest_size=16).hexdigest()
    except OSError:
        digest = f"unreadable:{stat.st_size}"
    return f"{digest}:{stat.st_mtime_ns}"


def compute_file_signatures(
    project_root: Path,
    *,
    exclude_patterns: Iterable[str] | None = None,
    packages: Iterable[str] | None = None,
) -> _Signatures:
    """Compute a digest per source file and the cache compatibility signatures."""
    signatures: _Signatures = {}
    root = project_root.resolve()
    normalized_excludes = normalize_exclude_patterns(exclude_patterns)

    # The same walk the graph is built from, so every file that can change the
    # graph is signed and nothing else is read.
    for file in scan_source_tree(root).files:
        file_path = Path(file.real_path)
        if is_resolved_path_excluded(file_path, root, normalized_excludes):
            continue
        signatures[file.real_path] = _content_signature(file_path)
    for excluded in normalized_excludes:
        signatures[f"__archetype_exclude__:{excluded}"] = -1.0
    for package in packages or ():
        signatures[f"__archetype_package__:{package}"] = -1.0
    signatures[_GRAPH_FORMAT_KEY] = float(GRAPH_FORMAT_VERSION)
    signatures[_ANALYZER_VERSION_KEY] = _analyzer_version()

    return signatures


def _valid_import_site(site: object, *, misrooted: bool = False) -> bool:
    if not isinstance(site, dict):
        return False
    return (
        isinstance(site.get("file"), str)
        and type(site.get("line")) is int
        and site["line"] >= 0
        and (
            isinstance(site.get("module"), str)
            if misrooted
            else site.get("kind") in IMPORT_KINDS
        )
    )


def _valid_edge_attributes(attributes: object) -> bool:
    if not isinstance(attributes, dict):
        return False
    # A plain directed graph may have no import attributes. When present,
    # validate the fields that the graph consumers rely on.
    if "file" in attributes and not isinstance(attributes["file"], str):
        return False
    if "line" in attributes and (
        type(attributes["line"]) is not int or attributes["line"] < 0
    ):
        return False
    if "kind" in attributes and attributes["kind"] not in IMPORT_KINDS:
        return False
    if "sites" in attributes:
        sites = attributes["sites"]
        return isinstance(sites, list) and all(
            _valid_import_site(site) for site in sites
        )
    return True


def _valid_graph_attributes(attributes: object) -> bool:
    if not isinstance(attributes, dict):
        return False
    external = attributes.get(EXTERNAL_IMPORTS_KEY, {})
    if not isinstance(external, dict) or not all(
        isinstance(targets, dict)
        and all(_valid_edge_attributes(edge) for edge in targets.values())
        for targets in external.values()
    ):
        return False
    misrooted = attributes.get(MISROOTED_IMPORTS_KEY, {})
    return isinstance(misrooted, dict) and all(
        isinstance(entry, dict)
        and isinstance(entry.get("local"), str)
        and isinstance(entry.get("import_root"), str)
        and isinstance(entry.get("sites"), list)
        and all(_valid_import_site(site, misrooted=True) for site in entry["sites"])
        for entry in misrooted.values()
    )


def _valid_module_files(files: object) -> bool:
    return isinstance(files, list) and all(isinstance(file, str) for file in files)


def _graph_from_json(payload: dict[str, object]) -> nx.DiGraph | None:
    attributes = payload.get("graph")
    nodes = payload.get("nodes")
    edges = payload.get("edges")
    if not isinstance(attributes, dict) or not _valid_graph_attributes(attributes):
        return None
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return None

    graph = nx.DiGraph()
    graph.graph.update(attributes)
    for node in nodes:
        if (
            not isinstance(node, list)
            or len(node) != 2
            or not isinstance(node[0], str)
            or not isinstance(node[1], dict)
            or not _valid_module_files(node[1].get(MODULE_FILES_KEY, []))
            or node[0] in graph
        ):
            return None
        graph.add_node(node[0])
        graph.nodes[node[0]].update(node[1])

    for edge in edges:
        if (
            not isinstance(edge, list)
            or len(edge) != 3
            or not isinstance(edge[0], str)
            or not isinstance(edge[1], str)
            or edge[0] not in graph
            or edge[1] not in graph
            or not isinstance(edge[2], dict)
            or not _valid_edge_attributes(edge[2])
            or graph.has_edge(edge[0], edge[1])
        ):
            return None
        graph.add_edge(edge[0], edge[1])
        graph.edges[edge[0], edge[1]].update(edge[2])
    return graph


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}")


def load_cached_graph(
    project_root: Path,
) -> tuple[nx.DiGraph | None, _Signatures | None]:
    """Load the JSON cache; missing, legacy and malformed caches are misses."""
    cache_path = get_cache_path(project_root)
    try:
        if not cache_path.is_file():
            return None, None
        # Never read the legacy pickle, even to migrate it.
        payload = json.loads(
            cache_path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant
        )
        if (
            not isinstance(payload, dict)
            or type(payload.get("version")) is not int
            or payload["version"] != _CACHE_JSON_VERSION
        ):
            return None, None
        signatures = payload.get("signatures")
        if not isinstance(signatures, dict) or not all(
            value is None
            or isinstance(value, str)
            or (type(value) in (int, float) and math.isfinite(value))
            for value in signatures.values()
        ):
            return None, None
        graph = _graph_from_json(payload)
        if graph is None:
            return None, None
        return graph, signatures
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return None, None


def is_cache_valid(
    cached_signatures: _Signatures | None,
    current_signatures: _Signatures,
) -> bool:
    """Return whether signatures match with a known analyzer version."""
    if cached_signatures is None or current_signatures.get(_ANALYZER_VERSION_KEY) is None:
        return False
    return cached_signatures == current_signatures


def save_cached_graph(
    project_root: Path,
    graph: nx.DiGraph,
    signatures: _Signatures,
) -> None:
    """Persist graph/signatures cache, ignoring any write failures."""
    cache_path = get_cache_path(project_root)
    try:
        _prepare_cache_dir(cache_path.parent)
        payload = {
            "version": _CACHE_JSON_VERSION,
            "signatures": signatures,
            "graph": graph.graph,
            "nodes": list(graph.nodes(data=True)),
            "edges": list(graph.edges(data=True)),
        }
        write_atomically(
            cache_path, json.dumps(payload, allow_nan=False, separators=(",", ":"))
        )
    except Exception:  # noqa: BLE001
        return

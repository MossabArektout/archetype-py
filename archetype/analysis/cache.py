"""Cache helpers for persisting and reusing built import graphs."""

from __future__ import annotations

import hashlib
import pickle
import tomllib
from collections.abc import Iterable
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

import networkx as nx

from archetype.analysis.files import write_atomically
from archetype.analysis.path_filters import is_path_excluded, normalize_exclude_patterns

# Bump when the shape of the cached graph changes, so caches written by an
# older version are rebuilt instead of reused.
GRAPH_FORMAT_VERSION = 4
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
_CACHE_FILE_NAME = "graph.pickle"
_CACHE_GITIGNORE = "# Created by archetype automatically.\n*\n"
# https://bford.info/cachedir/ : backup and archiving tools skip a tagged directory.
_CACHEDIR_TAG = (
    "Signature: 8a477f597d28d172789f06886806bc55\n"
    "# This file is a cache directory tag created by archetype.\n"
    "# For information about cache directory tags, see https://bford.info/cachedir/\n"
)


def get_cache_dir(project_root: Path) -> Path:
    """Return the directory archetype keeps its cache in."""
    return project_root.resolve() / CACHE_DIR_NAME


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
    if cache_dir.is_file():
        cache_dir.unlink()
    cache_dir.mkdir(exist_ok=True)
    gitignore = cache_dir / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(_CACHE_GITIGNORE, encoding="utf-8")
    tag = cache_dir / "CACHEDIR.TAG"
    if not tag.exists():
        tag.write_text(_CACHEDIR_TAG, encoding="utf-8")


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

    for file_path in root.rglob("*.py"):
        parts = file_path.parts
        if "__pycache__" in parts:
            continue
        if ".venv" in parts or "venv" in parts or "site-packages" in parts:
            continue
        if is_path_excluded(file_path, root, normalized_excludes):
            continue
        signatures[str(file_path.resolve())] = _content_signature(file_path)
    for excluded in normalized_excludes:
        signatures[f"__archetype_exclude__:{excluded}"] = -1.0
    for package in packages or ():
        signatures[f"__archetype_package__:{package}"] = -1.0
    signatures[_GRAPH_FORMAT_KEY] = float(GRAPH_FORMAT_VERSION)
    signatures[_ANALYZER_VERSION_KEY] = _analyzer_version()

    return signatures


def load_cached_graph(
    project_root: Path,
) -> tuple[nx.DiGraph | None, _Signatures | None]:
    """Load a cached graph and signatures if available and validly readable."""
    cache_path = get_cache_path(project_root)
    if not cache_path.is_file():
        return None, None

    try:
        payload = pickle.loads(cache_path.read_bytes())
        graph, signatures = payload
        if not isinstance(graph, nx.DiGraph):
            return None, None
        if not isinstance(signatures, dict):
            return None, None
        return graph, signatures
    except Exception:  # noqa: BLE001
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
        write_atomically(cache_path, pickle.dumps((graph, signatures)))
    except Exception:  # noqa: BLE001
        return

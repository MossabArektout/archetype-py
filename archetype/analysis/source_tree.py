"""One pruned walk over a project's directories, shared by everything that lists files.

``Path.resolve()`` asks the operating system about every path, which costs more
than parsing a small file. The walk starts from a resolved directory and reads
from each directory listing whether an entry is a link, so only links have to
be resolved: everything else is already at its real path.
"""

from __future__ import annotations

import os
import stat
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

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


def is_template_dir(name: str) -> bool:
    """Return whether a directory name is a project template placeholder.

    Cookiecutter and Copier name folders ``{{ cookiecutter.repo_name }}`` or
    ``{% if docs %}docs{% endif %}``. Other names that are not identifiers,
    such as ``opentelemetry-api``, can hold real packages and do not count.
    """
    return "{{" in name or "{%" in name


def is_ignored_dir(name: str) -> bool:
    """Return whether a directory is skipped while looking for modules.

    Besides the fixed list, every hidden directory (``.github``, ``.semgrep``,
    ``.claude`` ...) is skipped: a name starting with a dot cannot be imported,
    so the files inside are scripts or tool config, not modules of the project.
    Template folders cannot be imported either, and the files inside are often
    not valid Python until the template is filled in.
    """
    return name in _IGNORED_DIRS or name.startswith(".") or is_template_dir(name)


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A Python file found by the walk."""

    path: str
    """Absolute path, through any link it was found under."""
    real_path: str
    """The same file with every link resolved."""
    parts: tuple[str, ...]
    """Path segments below the walked directory, file name last."""


@dataclass(slots=True)
class SourceTree:
    """The Python files and directories below ``root``, ignored directories left out."""

    root: Path
    files: list[SourceFile] = field(default_factory=list)
    """Sorted by ``parts``, so the files below one directory are next to each other."""
    directories: list[tuple[str, ...]] = field(default_factory=list)
    """Segments below ``root`` of each directory, links to directories included."""

    def files_under(self, directory: Path) -> list[SourceFile] | None:
        """The files below ``directory``, or None when this walk did not cover it.

        ``parts`` of the returned files are relative to ``directory``.
        """
        if directory == self.root:
            return self.files
        try:
            prefix = directory.relative_to(self.root).parts
        except ValueError:
            return None
        if any(is_ignored_dir(part) for part in prefix):
            return None
        depth = len(prefix)
        found: list[SourceFile] = []
        for index in range(bisect_left(self.files, prefix, key=_parts), len(self.files)):
            file = self.files[index]
            if file.parts[:depth] != prefix:
                break
            found.append(SourceFile(file.path, file.real_path, file.parts[depth:]))
        return found


def _parts(file: SourceFile) -> tuple[str, ...]:
    return file.parts


def _is_link(entry: os.DirEntry[str]) -> bool:
    """Whether the entry is a symbolic link or, on Windows, any other reparse point."""
    if entry.is_symlink():
        return True
    if os.name != "nt":
        return False
    try:
        # Answered from the directory listing, without another system call.
        attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return True
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def scan_source_tree(root: Path) -> SourceTree:
    """Walk ``root`` once and return its Python files and directories.

    Ignored directories below ``root`` are not entered, and neither are
    symbolic links to directories. Directories that cannot be read are skipped.
    """
    resolved_root = root.resolve()
    tree = SourceTree(root=resolved_root)
    top = str(resolved_root)
    pending: list[tuple[str, str, tuple[str, ...]]] = [(top, top, ())]
    while pending:
        directory, real_directory, parts = pending.pop()
        try:
            with os.scandir(directory) as listing:
                entries = list(listing)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            try:
                is_directory = entry.is_dir()
            except OSError:
                is_directory = False
            if is_directory:
                if is_ignored_dir(name):
                    continue
                child_parts = (*parts, name)
                tree.directories.append(child_parts)
                if entry.is_symlink():
                    continue
                if _is_link(entry):
                    # A Windows junction. One that points back at a directory
                    # above itself would never end.
                    real_child = os.path.realpath(entry.path)
                    if Path(real_child) in (Path(real_directory), *Path(real_directory).parents):
                        continue
                else:
                    real_child = os.path.join(real_directory, name)
                pending.append((entry.path, real_child, child_parts))
            # normcase: Windows treats ``MODULE.PY`` as a Python file too.
            elif os.path.normcase(name).endswith(".py") and len(name) > len(".py"):
                real_path = (
                    os.path.realpath(entry.path)
                    if _is_link(entry)
                    else os.path.join(real_directory, name)
                )
                tree.files.append(SourceFile(entry.path, real_path, (*parts, name)))
    tree.files.sort(key=_parts)
    return tree

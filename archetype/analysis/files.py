"""Writing files so an interrupted write never leaves half a file behind."""

from __future__ import annotations

import os
import uuid
from pathlib import Path


def write_atomically(path: Path, data: str | bytes, *, encoding: str = "utf-8") -> None:
    """Replace ``path`` with ``data`` in one step.

    The data goes to a temporary file next to ``path``, which then replaces
    it, so a reader sees either the old file or the new one, never a
    truncated one. Text is written like ``Path.write_text`` writes it,
    with the platform's line endings. If writing fails, ``path`` is left as
    it was and the temporary file is removed.
    """
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex[:12]}.tmp")
    try:
        if isinstance(data, bytes):
            with temporary.open("xb") as handle:
                handle.write(data)
        else:
            with temporary.open("x", encoding=encoding) as handle:
                handle.write(data)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

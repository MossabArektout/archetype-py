"""Read the architecture standards declared for a project."""

from __future__ import annotations

from pathlib import Path

from archetype.analysis.ast_utils import read_source


def load_standards(project_root: Path, *, max_chars: int = 12000) -> str:
    """Read the declared architecture standards for a project."""
    root = project_root.resolve()
    pieces: list[str] = []
    sources = (
        ("architecture.py", root / "architecture.py"),
        ("ARCHITECTURE.md", root / "ARCHITECTURE.md"),
        ("docs/ARCHITECTURE.md", root / "docs" / "ARCHITECTURE.md"),
    )
    for label, path in sources:
        if not path.is_file():
            continue
        try:
            text = read_source(path) if path.suffix == ".py" else path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        pieces.append(f"--- {label} ---\n{text.strip()}")
    if not pieces:
        return ""
    combined = "\n\n".join(pieces)
    if len(combined) > max_chars:
        combined = combined[:max_chars] + "\n... (standards truncated)"
    return combined

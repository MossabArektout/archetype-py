"""Tests for reading a project's declared architecture standards."""

from __future__ import annotations

from pathlib import Path

from archetype.ai.standards import load_standards


def test_load_standards_reads_markdown(tmp_path: Path) -> None:
    (tmp_path / "ARCHITECTURE.md").write_text("# Standards\nLayers only.", encoding="utf-8")

    standards = load_standards(tmp_path)

    assert "ARCHITECTURE.md" in standards
    assert "Layers only." in standards

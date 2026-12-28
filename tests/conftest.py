"""Shared test helpers."""

from __future__ import annotations

from pathlib import Path

import pytest


def _write_modules(root: Path, modules: dict[str, str]) -> None:
    """Write a project from dotted module names to source code.

    A name that is the parent of another name becomes a package's
    ``__init__.py``; every other name becomes a ``.py`` file. Missing
    parent packages get an empty ``__init__.py``.
    """
    packages = {name.rsplit(".", 1)[0] for name in modules if "." in name}
    for name, source in modules.items():
        parts = name.split(".")
        for end in range(1, len(parts)):
            package = root.joinpath(*parts[:end])
            package.mkdir(parents=True, exist_ok=True)
            init = package / "__init__.py"
            if not init.exists():
                init.write_text("", encoding="utf-8")
        if name in packages:
            path = root.joinpath(*parts) / "__init__.py"
        else:
            path = root.joinpath(*parts[:-1]) / f"{parts[-1]}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


@pytest.fixture(autouse=True)
def _default_cache_location(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's own ARCHETYPE_CACHE_DIR out of the tests."""
    monkeypatch.delenv("ARCHETYPE_CACHE_DIR", raising=False)


@pytest.fixture
def write_modules():
    """Return a helper that writes ``{"pkg.mod": "source"}`` into a folder."""
    return _write_modules

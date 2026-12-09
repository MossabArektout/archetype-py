"""MkDocs build hooks for the documentation site (see ``hooks`` in website/mkdocs.yml)."""

from __future__ import annotations

import re

# Docstrings use Sphinx cross-reference roles such as :func:`run`. The API
# reference renders them as Markdown, where the role prefix would show up
# literally, so keep only the code span.
_SPHINX_ROLE = re.compile(r":(?:func|class|meth|attr|mod|data|exc):(<code>)~?")


def on_page_content(html: str, **_: object) -> str:
    return _SPHINX_ROLE.sub(r"\1", html)

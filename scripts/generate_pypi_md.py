#!/usr/bin/env python3
"""Regenerate PYPI.md from README.md.

PYPI.md is the long description published to PyPI (see ``readme`` in
``pyproject.toml``). It is generated from README.md so the two pages cannot
drift apart: content changes are made in README.md, this script adapts it
for PyPI, and CI fails if PYPI.md was not regenerated.

Transformations applied to README.md:

- the GitHub badge block at the top is dropped (repo badges do not render
  usefully on PyPI),
- relative links are rewritten to absolute github.com URLs (relative links
  break on PyPI),
- relative ``src``/``srcset`` image paths are rewritten to absolute
  raw.githubusercontent.com URLs,
- a generated-file marker header is prepended.

Usage:

    python scripts/generate_pypi_md.py           # rewrite PYPI.md
    python scripts/generate_pypi_md.py --check   # exit 1 if PYPI.md is stale
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
README_PATH = REPO / "README.md"
PYPI_PATH = REPO / "PYPI.md"
GITHUB_BASE = "https://github.com/MossabArektout/archetype-py"
RAW_BASE = "https://raw.githubusercontent.com/MossabArektout/archetype-py/main"

HEADER = (
    "<!-- PYPI.md is generated from README.md by scripts/generate_pypi_md.py. -->\n"
    "<!-- Do not edit it directly: edit README.md, then run the script. -->\n"
    "<!-- CI (ci.yml, packaging job) fails if this file is out of date. -->\n"
)

_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)\)")
_IMAGE_PATH = re.compile(r'\b(src|srcset)="(?!https?://|data:)(?:\./)?([^"\s]+)"')


def _split_fences(text: str) -> list[tuple[bool, str]]:
    """Split into (is_code, chunk) pairs, keeping fence markers intact."""
    chunks: list[tuple[bool, str]] = []
    code = False
    current: list[str] = []
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            chunks.append((code, "".join(current)))
            current = [line]
            code = not code
            continue
        current.append(line)
    chunks.append((code, "".join(current)))
    return chunks


def _absolute_url(target: str) -> str:
    path, _, fragment = target.partition("#")
    cleaned = path.removeprefix("./").removesuffix("/")
    if (REPO / cleaned).is_dir():
        kind = "tree"
    elif "." in Path(cleaned).name or (REPO / cleaned).is_file():
        kind = "blob"
    else:
        kind = "tree"
    url = f"{GITHUB_BASE}/{kind}/main/{cleaned}"
    if fragment:
        url += f"#{fragment}"
    return url


def _rewrite_links(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        if target.startswith(("http://", "https://", "#", "mailto:")):
            return match.group(0)
        return f"[{label}]({_absolute_url(target)})"

    text = _IMAGE_PATH.sub(rf'\1="{RAW_BASE}/\2"', text)
    return _LINK.sub(replace, text)


def generate(readme_text: str) -> str:
    lines = readme_text.splitlines()
    while lines and lines[0].lstrip().startswith("[!["):
        lines = lines[1:]
    while lines and not lines[0].strip():
        lines = lines[1:]

    transformed = ""
    for is_code, chunk in _split_fences("\n".join(lines) + "\n"):
        transformed += chunk if is_code else _rewrite_links(chunk)

    return HEADER + "\n" + transformed


def main() -> int:
    parser = argparse.ArgumentParser(description="Regenerate PYPI.md from README.md.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify PYPI.md matches README.md instead of rewriting it",
    )
    args = parser.parse_args()

    generated = generate(README_PATH.read_text(encoding="utf-8"))

    if args.check:
        current = PYPI_PATH.read_text(encoding="utf-8")
        if generated != current:
            print("PYPI.md is out of date. Run: python scripts/generate_pypi_md.py")
            return 1
        print("PYPI.md is in sync with README.md.")
        return 0

    PYPI_PATH.write_text(generated, encoding="utf-8")
    print(f"Rewrote {PYPI_PATH.name} from {README_PATH.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

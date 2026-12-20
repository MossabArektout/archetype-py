"""Checks on the composite GitHub Action defined in action.yml."""

from __future__ import annotations

import re
from pathlib import Path

ACTION = Path(__file__).resolve().parents[1] / "action.yml"


def test_action_inputs_never_appear_inside_a_script() -> None:
    """Regression: inputs pasted into a run script could run commands.

    An expression may only be a whole YAML value, such as an ``env:`` entry
    or an input passed ``with:`` to another action. Scripts read inputs from
    environment variables.
    """
    for number, line in enumerate(ACTION.read_text(encoding="utf-8").splitlines(), start=1):
        if "${{" in line:
            assert re.fullmatch(r"\s+[\w-]+: \$\{\{ inputs\.[\w-]+ \}\}", line), (
                f"action.yml:{number}: an expression outside a plain value: {line.strip()}"
            )


def test_action_scripts_read_every_input_they_need_from_the_environment() -> None:
    text = ACTION.read_text(encoding="utf-8")

    for variable in ("ARCHETYPE_VERSION", "ARCHETYPE_PATH", "ARCHETYPE_ARGS", "ARCHETYPE_ANNOTATIONS"):
        assert f"{variable}: ${{{{ inputs." in text
        assert text.count(variable) >= 2, f"{variable} is set but never read"


def test_action_defaults_to_the_newest_python() -> None:
    """Regression: a 3.11 default could not parse 3.12+ syntax such as def f[T]()."""
    text = ACTION.read_text(encoding="utf-8")

    python_input = text.split("  python-version:\n", 1)[1].split("\n  version:", 1)[0]
    assert 'default: "3.x"' in python_input

"""Tests for the static safety check applied to AI-drafted rules."""

from __future__ import annotations

import pytest

from archetype.ai.interview import generate_rules, render_architecture
from archetype.ai.safety import validate_rule_source

_SAFE_RULE = (
    '@rule("no-db")\n'
    "def no_db() -> None:\n"
    '    imports("pkg.api").must_not_import("pkg.db")\n'
)


@pytest.mark.parametrize(
    "source",
    [
        "import os\n" + _SAFE_RULE,
        '@rule("x")\ndef x() -> None:\n    __import__("os")\n',
        '@rule("x")\ndef x() -> None:\n    open("out.txt")\n',
        '@rule("x")\ndef x() -> None:\n    imports("a").__getattribute__("b")\n',
        '@rule("x")\n@rule("y")\ndef x() -> None:\n'
        '    imports("a").must_not_import("b")\n',
        '@rule("x")\ndef x(value=1) -> None:\n'
        '    imports("a").must_not_import("b")\n',
        '@rule("x")\ndef x() -> None:\n    imports(f"{pkg}").must_not_import("b")\n',
        _SAFE_RULE + "\nside_effect()\n",
        "from archetype import rule\n",
    ],
)
def test_rejects_unsafe_sources(source: str) -> None:
    with pytest.raises(ValueError):
        validate_rule_source(source)


def test_accepts_docstring_and_future_import() -> None:
    source = (
        '"""A drafted rule."""\n'
        "from __future__ import annotations\n"
        "from archetype import imports, rule\n"
        + _SAFE_RULE
    )

    validate_rule_source(source)


_ACCEPTED_ANSWERS = [
    {"no_cycles": True},
    {"layers": ["pkg.api", "pkg.db"]},
    {"layers": ["pkg.api", "pkg.db"], "layers_adjacent": True},
    {"forbidden": ["pkg.api -> pkg.db"]},
    {"independent": ["pkg.billing", "pkg.orders"]},
    {"internal": ["pkg.billing.internal -> pkg.billing"]},
    {"public_api": ["pkg.billing"]},
    {"deprecated": ["pkg.legacy@2026-11-01"]},
    {"class_patterns": ["pkg.models :: [A-Z][A-Za-z0-9]*"]},
    {"fan_in": ["pkg.utils :: 30"]},
    {"fan_out": ["pkg.api :: 10"]},
]


@pytest.mark.parametrize("answers", _ACCEPTED_ANSWERS)
def test_accepts_every_generated_rule_kind(answers: dict[str, object]) -> None:
    generated = generate_rules(answers, scope="pkg")

    assert len(generated.blocks) == 1
    validate_rule_source(render_architecture(generated, scope="pkg"))


def test_rejects_a_draft_with_more_than_one_rule() -> None:
    generated = generate_rules(
        {"no_cycles": True, "forbidden": ["pkg.api -> pkg.db"]},
        scope="pkg",
    )
    source = render_architecture(generated, scope="pkg")

    assert len(generated.blocks) == 2
    with pytest.raises(ValueError):
        validate_rule_source(source)

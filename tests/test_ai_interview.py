"""Tests for the senior architecture questionnaire and rule rendering."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from archetype.ai.config import AIConfig
from archetype.ai.errors import AIResponseError
from archetype.ai.interview import (
    QUESTIONS,
    VALIDATION_ERROR,
    VALIDATION_FAILS,
    VALIDATION_MISSING,
    VALIDATION_OK,
    _q,
    classify_result,
    draft_rule_with_ai,
    generate_rules,
    load_answers,
    overall_validation_status,
    render_answers_template,
    render_architecture,
    render_fragment,
    rule_names,
    validate_generated_source,
)


def _make_project(root: Path) -> Path:
    package = root / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from pkg import db\n", encoding="utf-8")
    (package / "db.py").write_text("VALUE = 1\n", encoding="utf-8")
    return root


def _full_answers() -> dict[str, object]:
    return {
        "no_cycles": True,
        "layers": ["pkg.api", "pkg.services", "pkg.db"],
        "layers_adjacent": True,
        "forbidden": ["pkg.api -> pkg.db"],
        "independent": ["pkg.billing", "pkg.orders"],
        "internal": ["pkg.billing.internal -> pkg.billing"],
        "public_api": ["pkg.billing"],
        "deprecated": ["pkg.legacy@2026-11-01"],
        "class_patterns": ["pkg.models :: [A-Z][A-Za-z0-9]*"],
        "fan_in": ["pkg.utils :: 30"],
        "fan_out": ["pkg.api :: 10"],
    }


def test_generate_rules_produces_valid_python() -> None:
    generated = generate_rules(_full_answers(), scope="pkg")
    source = render_architecture(generated, scope="pkg")

    ast.parse(source)
    names = [block.name for block in generated.blocks]
    assert "no-import-cycles" in names
    assert "layers-flow-downward" in names
    assert "pkg-api-must-not-import-pkg-db" in names
    assert "independent-packages" in names
    assert "protect-pkg-billing-internal" in names
    assert "public-api-pkg-billing" in names
    assert "deprecated-pkg-legacy" in names
    assert "fan-in-pkg-utils" in names
    assert "fan-out-pkg-api" in names
    assert ".are_adjacent()" in source
    assert 'sunset="2026-11-01"' in source


def test_render_fragment_has_markers() -> None:
    generated = generate_rules({"no_cycles": True}, scope="pkg")

    fragment = render_fragment(generated)

    assert "# >>> Added by archetype ai interview >>>" in fragment
    assert "# <<< Added by archetype ai interview <<<" in fragment
    assert "no_cycles(\"pkg\")" in fragment


def test_generate_rules_rejects_bad_pair() -> None:
    with pytest.raises(ValueError):
        generate_rules({"forbidden": ["pkg.api pkg.db"]}, scope="pkg")


def test_generate_rules_rejects_bad_regex() -> None:
    with pytest.raises(ValueError):
        generate_rules({"class_patterns": ["pkg.models :: ("]}, scope="pkg")


def test_generate_rules_rejects_bad_sunset() -> None:
    with pytest.raises(ValueError):
        generate_rules({"deprecated": ["pkg.legacy@not-a-date"]}, scope="pkg")


def test_template_contains_every_question() -> None:
    template = render_answers_template()

    for question in QUESTIONS:
        assert question.id in template


def test_load_answers_roundtrip(tmp_path: Path) -> None:
    answers_path = tmp_path / "answers.toml"
    answers_path.write_text(
        "\n".join(
            [
                "no_cycles = true",
                'layers = ["pkg.api", "pkg.db"]',
                'forbidden = ["pkg.api -> pkg.db"]',
                'extra_policy = ""',
            ]
        ),
        encoding="utf-8",
    )

    answers = load_answers(answers_path)

    assert answers["no_cycles"] is True
    assert answers["layers"] == ["pkg.api", "pkg.db"]
    assert answers["forbidden"] == ["pkg.api -> pkg.db"]


def test_load_answers_rejects_unknown_key(tmp_path: Path) -> None:
    answers_path = tmp_path / "answers.toml"
    answers_path.write_text("unknown = true\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_answers(answers_path)


def test_validate_generated_source_runs_rules(tmp_path: Path) -> None:
    _make_project(tmp_path)
    generated = generate_rules(
        {"forbidden": ["pkg.api -> pkg.db"]},
        scope="pkg",
    )
    source = render_architecture(generated, scope="pkg")

    results = validate_generated_source(tmp_path, source)

    assert len(results) == 1
    assert results[0].name == "pkg-api-must-not-import-pkg-db"
    assert results[0].passed is False
    assert results[0].error is None
    assert len(results[0].violations) == 1


class FakeDrafter:
    def __init__(self, code: str) -> None:
        self.code = code

    def complete(self, messages, **_kwargs):
        return self.code


def test_draft_rule_with_ai_validates_drafted_code(tmp_path: Path) -> None:
    _make_project(tmp_path)
    fake = FakeDrafter(
        '@rule("no-db-import")\n'
        "def no_db_import() -> None:\n"
        '    imports("pkg.api").must_not_import("pkg.db")\n'
    )

    code, results = draft_rule_with_ai(
        "The api package must not import the database.",
        config=AIConfig(enabled=True, api_key="key"),
        standards="",
        scope="pkg",
        project_root=tmp_path,
        client=fake,
    )

    assert 'must_not_import("pkg.db")' in code
    assert any(result.name == "no-db-import" for result in results)


def test_draft_rule_with_ai_rejects_invalid_python(tmp_path: Path) -> None:
    _make_project(tmp_path)
    fake = FakeDrafter("this is not python")

    with pytest.raises(AIResponseError):
        draft_rule_with_ai(
            "policy",
            config=AIConfig(enabled=True, api_key="key"),
            standards="",
            scope="pkg",
            project_root=tmp_path,
            client=fake,
        )


def test_draft_rule_with_ai_never_executes_unsafe_code(tmp_path: Path) -> None:
    _make_project(tmp_path)
    target = tmp_path / "created.txt"
    fake = FakeDrafter(
        '@rule("write-file")\n'
        "def write_file() -> None:\n"
        f"    open({str(target)!r}, 'w').write('created')\n"
    )

    with pytest.raises(AIResponseError):
        draft_rule_with_ai(
            "Write a file.",
            config=AIConfig(enabled=True, api_key="key"),
            standards="",
            scope="pkg",
            project_root=tmp_path,
            client=fake,
        )

    assert not target.exists()


def _rule_source(body: str, *, name: str = "draft") -> str:
    return (
        "from archetype import imports, rule\n\n"
        f'@rule("{name}")\n'
        "def draft() -> None:\n"
        f"    {body}\n"
    )


def test_validate_generated_source_classifies_ok(tmp_path: Path) -> None:
    _make_project(tmp_path)

    results = validate_generated_source(
        tmp_path, _rule_source('imports("pkg.db").must_not_import("pkg.api")')
    )

    assert classify_result(results[0]) == VALIDATION_OK
    assert overall_validation_status(results) == VALIDATION_OK


def test_validate_generated_source_classifies_fails(tmp_path: Path) -> None:
    _make_project(tmp_path)

    results = validate_generated_source(
        tmp_path, _rule_source('imports("pkg.api").must_not_import("pkg.db")')
    )

    assert classify_result(results[0]) == VALIDATION_FAILS
    assert len(results[0].violations) == 1


def test_validate_generated_source_classifies_missing(tmp_path: Path) -> None:
    _make_project(tmp_path)

    results = validate_generated_source(
        tmp_path, _rule_source('imports("pkg.api").must_not_import("pkg.ghost")')
    )

    assert classify_result(results[0]) == VALIDATION_MISSING
    assert any(
        "matched 0 modules" in message
        for message in results[0].violation_context
    )


def test_validate_generated_source_classifies_error(tmp_path: Path) -> None:
    _make_project(tmp_path)

    results = validate_generated_source(
        tmp_path, _rule_source('imports("pkg.api").max_depth(0)')
    )

    assert classify_result(results[0]) == VALIDATION_ERROR
    assert overall_validation_status(results) == VALIDATION_ERROR


def test_validate_generated_source_detects_src_layout(tmp_path: Path) -> None:
    package = tmp_path / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from pkg import db\n", encoding="utf-8")
    (package / "db.py").write_text("VALUE = 1\n", encoding="utf-8")

    results = validate_generated_source(
        tmp_path, _rule_source('imports("pkg.api").must_not_import("pkg.db")')
    )

    assert len(results) == 1
    assert classify_result(results[0]) == VALIDATION_FAILS
    assert len(results[0].violations) == 1


def test_validate_generated_source_wraps_duplicate_rule_names(
    tmp_path: Path,
) -> None:
    _make_project(tmp_path)
    source = (
        "from archetype import rule\n\n"
        '@rule("duplicate")\ndef first() -> None:\n    pass\n\n'
        '@rule("duplicate")\ndef second() -> None:\n    pass\n'
    )

    with pytest.raises(ValueError, match="already registered"):
        validate_generated_source(tmp_path, source)


def test_draft_rule_with_ai_rejects_missing_patterns(tmp_path: Path) -> None:
    _make_project(tmp_path)
    fake = FakeDrafter(
        '@rule("ghost")\n'
        "def ghost() -> None:\n"
        '    imports("pkg.api").must_not_import("pkg.ghost")\n'
    )

    with pytest.raises(AIResponseError, match="MISSING"):
        draft_rule_with_ai(
            "Nothing may reference the ghost package.",
            config=AIConfig(enabled=True, api_key="key"),
            standards="",
            scope="pkg",
            project_root=tmp_path,
            client=fake,
        )


def test_draft_rule_with_ai_rejects_runtime_errors(tmp_path: Path) -> None:
    _make_project(tmp_path)
    fake = FakeDrafter(
        '@rule("too-shallow")\n'
        "def too_shallow() -> None:\n"
        '    imports("pkg.api").max_depth(0)\n'
    )

    with pytest.raises(AIResponseError, match="ERROR"):
        draft_rule_with_ai(
            "Limit import depth.",
            config=AIConfig(enabled=True, api_key="key"),
            standards="",
            scope="pkg",
            project_root=tmp_path,
            client=fake,
        )


def test_draft_rule_with_ai_allows_failing_draft(tmp_path: Path) -> None:
    _make_project(tmp_path)
    fake = FakeDrafter(
        '@rule("no-db")\n'
        "def no_db() -> None:\n"
        '    imports("pkg.api").must_not_import("pkg.db")\n'
    )

    code, results = draft_rule_with_ai(
        "The api package must not import the database.",
        config=AIConfig(enabled=True, api_key="key"),
        standards="",
        scope="pkg",
        project_root=tmp_path,
        client=fake,
    )

    assert "must_not_import" in code
    assert classify_result(results[0]) == VALIDATION_FAILS


def test_generate_rules_skips_reserved_names() -> None:
    generated = generate_rules({"no_cycles": True}, reserved_names={"no-import-cycles"})

    assert [block.name for block in generated.blocks] == ["no-import-cycles-2"]


def test_rule_names_reads_decorators_without_executing() -> None:
    source = (
        "raise SystemExit('must not run')\n"
        "@rule('a')\n"
        "def one(): ...\n"
        "@archetype.rule(name='b')\n"
        "def two(): ...\n"
        "@other('c')\n"
        "def three(): ...\n"
    )

    assert rule_names(source) == {"a", "b"}
    assert rule_names("def (") == set()


@pytest.mark.parametrize(
    "text",
    ["plain", "two\nlines", 'quote " and \\ backslash', "tab\there", "emoji \U0001f600 and caf\u00e9"],
)
def test_q_produces_a_python_literal_that_round_trips(text: str) -> None:
    assert ast.literal_eval(_q(text)) == text

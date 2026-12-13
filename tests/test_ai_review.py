"""Tests for grounded review context and structured findings parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from archetype.ai.config import AIConfig
from archetype.ai.review import (
    Finding,
    ReviewContext,
    ReviewReport,
    build_graph_facts,
    build_review_context,
    collect_targets,
    format_review_text,
    load_standards,
    parse_review_payload,
    run_review,
    should_fail,
)


def _make_project(root: Path) -> Path:
    package = root / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from pkg import db\n", encoding="utf-8")
    (package / "db.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "architecture.py").write_text(
        "from archetype import rule\n\n"
        "@rule('api-no-db')\n"
        "def api_no_db() -> None:\n"
        "    from archetype import imports\n"
        "    imports('pkg.api').must_not_import('pkg.db')\n",
        encoding="utf-8",
    )
    return root


def test_collect_targets_explicit_files(tmp_path: Path) -> None:
    _make_project(tmp_path)

    selected, truncated, discovered = collect_targets(
        tmp_path, files=["pkg/api.py"], max_files=10
    )

    assert [path.name for path in selected] == ["api.py"]
    assert truncated is False
    assert discovered == 1


def test_collect_targets_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        collect_targets(tmp_path, files=["missing.py"])


def test_collect_targets_truncates(tmp_path: Path) -> None:
    _make_project(tmp_path)

    selected, truncated, discovered = collect_targets(tmp_path, max_files=1)

    assert len(selected) == 1
    assert truncated is True
    assert discovered >= 3


def test_build_review_context_includes_standards_graph_and_code(tmp_path: Path) -> None:
    _make_project(tmp_path)

    context = build_review_context(tmp_path, max_files=10, max_snippet_chars=8000)

    assert context.scope == "pkg"
    assert "from archetype import rule" in context.standards
    assert "pkg.api -> pkg.db" in context.graph_facts
    assert "pkg/api.py" in context.code_blocks
    assert any(target.endswith("api.py") for target in context.targets)


def test_build_graph_facts_reports_empty_project(tmp_path: Path) -> None:
    facts = build_graph_facts(tmp_path)

    assert "Modules discovered: 0" in facts
    assert "no Python modules" in facts


def test_load_standards_reads_markdown(tmp_path: Path) -> None:
    (tmp_path / "ARCHITECTURE.md").write_text("# Standards\nLayers only.", encoding="utf-8")

    standards = load_standards(tmp_path)

    assert "ARCHITECTURE.md" in standards
    assert "Layers only." in standards


def test_parse_review_payload_normalizes_and_sorts() -> None:
    payload = {
        "summary": "Needs work.",
        "findings": [
            {
                "severity": "warning",
                "message": "Reaches into db",
                "path": "pkg/api.py",
                "line": "7",
                "standard": "api-no-db",
                "fix": "Use a service.",
                "confidence": 1.5,
            },
            {
                "severity": "critical",
                "summary": "Creates a cycle",
                "file": "pkg/db.py",
                "line": 2,
            },
            {"severity": "low"},
        ],
        "questions": ["Why does api know db?", 42],
    }

    report = parse_review_payload(payload)

    assert report.summary == "Needs work."
    assert [finding.severity for finding in report.findings] == ["high", "medium"]
    assert report.findings[0].file == "pkg/db.py"
    high = [finding for finding in report.findings if finding.severity == "high"][0]
    assert high.summary == "Creates a cycle"
    medium = [finding for finding in report.findings if finding.severity == "medium"][0]
    assert medium.rule == "api-no-db"
    assert medium.line == 7
    assert medium.confidence == 1.0
    assert report.questions == ["Why does api know db?"]


def test_should_fail_thresholds() -> None:
    report = ReviewReport(
        findings=[
            Finding(severity="medium", summary="m"),
            Finding(severity="low", summary="l"),
        ]
    )

    assert should_fail(report, "off") is False
    assert should_fail(report, "high") is False
    assert should_fail(report, "medium") is True
    assert should_fail(report, "low") is True


class FakeClient:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.messages: list[dict[str, str]] | None = None

    def complete_json(self, messages, **_kwargs):
        self.messages = list(messages)
        return self.payload


def test_run_review_sends_grounded_messages(tmp_path: Path) -> None:
    _make_project(tmp_path)
    context = build_review_context(tmp_path, max_files=10)
    fake = FakeClient({"summary": "ok", "findings": [], "questions": []})

    report = run_review(
        AIConfig(enabled=True, api_key="key"),
        context,
        client=fake,
        extra_questions=["Does this respect the transaction boundary?"],
    )

    assert report.findings == []
    assert fake.messages is not None
    user_prompt = fake.messages[-1]["content"]
    assert "pkg.api -> pkg.db" in user_prompt
    assert "Does this respect the transaction boundary?" in user_prompt


def test_format_review_text_lists_findings_and_questions() -> None:
    context = ReviewContext(
        project_root=Path("."),
        scope="pkg",
        standards="",
        graph_facts="",
        code_blocks="",
        targets=["pkg/api.py"],
    )
    report = ReviewReport(
        summary="One concern.",
        findings=[
            Finding(
                severity="high",
                summary="API imports DB",
                rule="api-no-db",
                file="pkg/api.py",
                line=7,
                suggestion="Use a service",
                confidence=0.9,
            )
        ],
        questions=["Why?"],
    )

    text = format_review_text(report, context)

    assert "One concern." in text
    assert "pkg/api.py:7" in text
    assert "API imports DB" in text
    assert "Use a service" in text
    assert "Why?" in text

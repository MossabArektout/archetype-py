"""Tests for per-import exceptions: Allow(...) and the allow= argument of rules."""

from __future__ import annotations

from pathlib import Path

import pytest

import archetype
from archetype import Allow, imports, module
from archetype.analysis.allow import clear_allowed_imports, get_allowed_imports
from archetype.analysis.models import AllowedImport, RuleResult
from archetype.dsl.query import (
    clear_pattern_diagnostics,
    get_pattern_diagnostics,
    load_project,
)
from archetype.project import set_default_project
from archetype.reporter import format_results, format_results_json, format_results_sarif
from archetype.rule import registry
from archetype.rules import independent, layers

REASON = "health check pings the database"


@pytest.fixture(autouse=True)
def isolated_global_state():
    set_default_project(None)
    registry.clear()
    clear_pattern_diagnostics()
    clear_allowed_imports()
    yield
    set_default_project(None)
    registry.clear()
    clear_pattern_diagnostics()
    clear_allowed_imports()


def _stale_messages() -> list[str]:
    return [message for message in get_pattern_diagnostics() if message.startswith("Stale")]


def _api_db_project(write_modules, root: Path) -> None:
    write_modules(
        root,
        {
            "myapp.api.health": "from myapp.db import ping\n",
            "myapp.api.users": "from myapp.db import models\n",
            "myapp.db.ping": "",
            "myapp.db.models": "",
        },
    )


# --- Allow itself -----------------------------------------------------------


def test_allow_requires_a_reason() -> None:
    with pytest.raises(ValueError, match=r"Allow\('a', 'b'\) needs a reason"):
        Allow("a", "b")


def test_allow_rejects_a_blank_reason() -> None:
    with pytest.raises(ValueError, match="needs a reason"):
        Allow("a", "b", reason="   ")


def test_allow_rejects_a_non_string_pattern() -> None:
    with pytest.raises(TypeError, match="source must be a module pattern string"):
        Allow(["a"], "b", reason=REASON)  # type: ignore[arg-type]


def test_allow_rejects_an_invalid_pattern() -> None:
    with pytest.raises(ValueError, match="cannot end with a dot"):
        Allow("a.", "b", reason=REASON)


def test_allow_matches_descendants_and_wildcards() -> None:
    allow = Allow("myapp.api.**", "myapp.db", reason=REASON)

    assert allow.matches("myapp.api.v1.health", "myapp.db.ping")
    assert not allow.matches("myapp.web.health", "myapp.db.ping")


def test_allow_argument_must_be_a_list(write_modules, tmp_path: Path) -> None:
    _api_db_project(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(TypeError, match=r"allow must be a list of Allow exceptions"):
        imports("myapp.api").must_not_import(
            "myapp.db", allow=Allow("myapp.api.health", "myapp.db.ping", reason=REASON)  # type: ignore[arg-type]
        )


def test_allow_argument_only_takes_allow_objects(write_modules, tmp_path: Path) -> None:
    _api_db_project(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(TypeError, match="allow takes Allow exceptions, not tuple"):
        imports("myapp.api").must_not_import(
            "myapp.db", allow=[("myapp.api.health", "myapp.db.ping")]  # type: ignore[list-item]
        )


# --- must_not_import ----------------------------------------------------------


def test_must_not_import_skips_the_allowed_import_only(write_modules, tmp_path: Path) -> None:
    _api_db_project(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        imports("myapp.api").must_not_import(
            "myapp.db", allow=[Allow("myapp.api.health", "myapp.db.ping", reason=REASON)]
        )

    assert [(v.module, v.target) for v in error.value.violations] == [
        ("myapp.api.users", "myapp.db.models")
    ]
    [allowed] = get_allowed_imports()
    assert (allowed.module, allowed.target, allowed.reason) == (
        "myapp.api.health",
        "myapp.db.ping",
        REASON,
    )
    assert Path(allowed.file).name == "health.py"
    assert allowed.line == 1
    assert _stale_messages() == []


def test_must_not_import_passes_when_every_import_is_allowed(
    write_modules, tmp_path: Path
) -> None:
    _api_db_project(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    imports("myapp.api").must_not_import(
        "myapp.db", allow=[Allow("myapp.api.*", "myapp.db", reason=REASON)]
    )

    assert len(get_allowed_imports()) == 2


def test_must_not_import_flags_a_stale_exception(write_modules, tmp_path: Path) -> None:
    _api_db_project(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError):
        imports("myapp.api").must_not_import(
            "myapp.db",
            allow=[
                Allow("myapp.api.health", "myapp.db.ping", reason=REASON),
                Allow("myapp.api.admin", "myapp.db.ping", reason=REASON),
            ],
        )

    assert _stale_messages() == [
        "Stale exception: Allow('myapp.api.admin', 'myapp.db.ping') matches no import "
        "this rule reports. Remove it."
    ]


def test_an_exception_for_an_import_the_rule_does_not_report_is_stale(
    write_modules, tmp_path: Path
) -> None:
    """The import exists, but this rule never reports it: the exception does nothing."""
    _api_db_project(write_modules, tmp_path)
    load_project(tmp_path, no_cache=True)

    imports("myapp.api").must_not_import(
        "myapp.web", allow=[Allow("myapp.api.health", "myapp.db.ping", reason=REASON)]
    )

    assert len(_stale_messages()) == 1


def test_must_not_import_allows_an_external_package(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.domain.clock": "import requests\n",
            "myapp.domain.order": "import requests\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        imports("myapp.domain").must_not_import(
            "requests", allow=[Allow("myapp.domain.clock", "requests", reason=REASON)]
        )

    assert [v.module for v in error.value.violations] == ["myapp.domain.order"]
    assert [a.module for a in get_allowed_imports()] == ["myapp.domain.clock"]


# --- must_not_depend_on -------------------------------------------------------


def test_must_not_depend_on_leaves_the_allowed_import_out_of_the_search(
    write_modules, tmp_path: Path
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.api.health": "from myapp.services import probe\n",
            "myapp.services.probe": "from myapp.db import ping\n",
            "myapp.db.ping": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    imports("myapp.api").must_not_depend_on(
        "myapp.db", allow=[Allow("myapp.services.probe", "myapp.db.ping", reason=REASON)]
    )

    assert [(a.module, a.target) for a in get_allowed_imports()] == [
        ("myapp.services.probe", "myapp.db.ping")
    ]
    assert _stale_messages() == []


def test_must_not_depend_on_allowing_a_submodule_does_not_leave_its_package(
    write_modules, tmp_path: Path
) -> None:
    """Importing myapp.db.ping runs myapp/db/__init__.py; that must be allowed too."""
    write_modules(
        tmp_path,
        {
            "myapp.api.health": "from myapp.db import ping\n",
            "myapp.db": "",
            "myapp.db.ping": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    imports("myapp.api").must_not_depend_on(
        "myapp.db", allow=[Allow("myapp.api.health", "myapp.db.ping", reason=REASON)]
    )


def test_must_not_depend_on_still_reports_another_chain(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.api.health": (
                "from myapp.services import probe\nfrom myapp.services import other\n"
            ),
            "myapp.services.probe": "from myapp.db import ping\n",
            "myapp.services.other": "from myapp.db import ping\n",
            "myapp.db.ping": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        imports("myapp.api").must_not_depend_on(
            "myapp.db", allow=[Allow("myapp.services.probe", "myapp.db.ping", reason=REASON)]
        )

    messages = [v.message for v in error.value.violations]
    assert "myapp.api.health → myapp.services.other → myapp.db.ping" in messages
    assert not any("myapp.services.probe" in message for message in messages)


def test_must_not_depend_on_flags_an_exception_off_every_chain(
    write_modules, tmp_path: Path
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.api.health": "",
            "myapp.jobs.cleanup": "from myapp.db import ping\n",
            "myapp.db.ping": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    imports("myapp.api").must_not_depend_on(
        "myapp.db", allow=[Allow("myapp.jobs.cleanup", "myapp.db.ping", reason=REASON)]
    )

    assert len(_stale_messages()) == 1


def test_must_not_depend_on_allows_an_external_import(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.domain.order": "from myapp.infra import db\n",
            "myapp.infra.db": "import sqlalchemy\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    imports("myapp.domain").must_not_depend_on(
        "sqlalchemy", allow=[Allow("myapp.infra.db", "sqlalchemy", reason=REASON)]
    )

    assert [(a.module, a.target) for a in get_allowed_imports()] == [
        ("myapp.infra.db", "sqlalchemy")
    ]
    assert _stale_messages() == []


# --- other import rules ---------------------------------------------------------


def test_must_only_import_from_accepts_exceptions(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.domain.order": "from myapp.infra import clock\n",
            "myapp.infra.clock": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    imports("myapp.domain").must_only_import_from(
        "myapp.domain", allow=[Allow("myapp.domain.order", "myapp.infra.clock", reason=REASON)]
    )

    assert len(get_allowed_imports()) == 1


def test_max_depth_accepts_exceptions(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.api": "from myapp.billing.internal import db\n",
            "myapp.billing.internal.db": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    imports("myapp.api").max_depth(
        3, allow=[Allow("myapp.api", "myapp.billing.internal.db", reason=REASON)]
    )


def test_only_imported_within_accepts_exceptions(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.billing.internal.ledger": "",
            "myapp.reports.monthly": "from myapp.billing.internal import ledger\n",
            "myapp.reports.yearly": "from myapp.billing.internal import ledger\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError) as error:
        module("myapp.billing.internal").only_imported_within(
            "myapp.billing",
            allow=[Allow("myapp.reports.monthly", "myapp.billing.internal", reason=REASON)],
        )

    assert [v.module for v in error.value.violations] == ["myapp.reports.yearly"]


def _layered(write_modules, root: Path, *, domain_source: str) -> None:
    write_modules(
        root,
        {
            "myapp.api.views": "from myapp.services import billing\n",
            "myapp.services.billing": "from myapp.domain import order\n",
            "myapp.domain.order": domain_source,
            "myapp.utils.helpers": "from myapp.api import views\n",
        },
    )


def test_are_ordered_accepts_exceptions(write_modules, tmp_path: Path) -> None:
    _layered(write_modules, tmp_path, domain_source="from myapp.api import views\n")
    load_project(tmp_path, no_cache=True)

    layers(["myapp.api", "myapp.services", "myapp.domain"]).are_ordered(
        allow=[Allow("myapp.domain.order", "myapp.api.views", reason=REASON)]
    )


def test_are_ordered_indirect_leaves_the_allowed_import_out_of_chains(
    write_modules, tmp_path: Path
) -> None:
    _layered(write_modules, tmp_path, domain_source="from myapp.utils import helpers\n")
    load_project(tmp_path, no_cache=True)

    with pytest.raises(AssertionError):
        layers(["myapp.api", "myapp.services", "myapp.domain"]).are_ordered(indirect=True)

    layers(["myapp.api", "myapp.services", "myapp.domain"]).are_ordered(
        indirect=True,
        allow=[Allow("myapp.utils.helpers", "myapp.api.views", reason=REASON)],
    )
    assert _stale_messages() == []


def test_are_adjacent_accepts_exceptions(write_modules, tmp_path: Path) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.api.views": "from myapp.domain import order\n",
            "myapp.services.billing": "",
            "myapp.domain.order": "",
        },
    )
    load_project(tmp_path, no_cache=True)

    layers(["myapp.api", "myapp.services", "myapp.domain"]).are_adjacent(
        allow=[Allow("myapp.api.views", "myapp.domain.order", reason=REASON)]
    )


def test_independent_accepts_exceptions_direct_and_indirect(
    write_modules, tmp_path: Path
) -> None:
    write_modules(
        tmp_path,
        {
            "myapp.billing.invoice": (
                "from myapp.orders import order\nfrom myapp.shared import helpers\n"
            ),
            "myapp.orders.order": "",
            "myapp.shared.helpers": "from myapp.orders import order\n",
        },
    )
    load_project(tmp_path, no_cache=True)

    independent(
        ["myapp.billing", "myapp.orders"],
        indirect=True,
        allow=[
            Allow("myapp.billing.invoice", "myapp.orders.order", reason=REASON),
            Allow("myapp.shared.helpers", "myapp.orders.order", reason=REASON),
        ],
    )
    assert _stale_messages() == []


# --- running rules and reporting ----------------------------------------------


_RULES_WITH_EXCEPTIONS = """
from archetype import Allow, imports, rule


@rule("api-must-not-import-db")
def api_must_not_import_db():
    imports("myapp.api").must_not_import(
        "myapp.db",
        allow=[
            Allow("myapp.api.health", "myapp.db.ping", reason="health check pings the database"),
            Allow("myapp.api.users", "myapp.db.models", reason="legacy admin screen"),
        ],
    )


@rule("stale-exception")
def stale_exception():
    imports("myapp.api").must_not_import(
        "myapp.web",
        allow=[Allow("myapp.api.health", "myapp.web", reason="no longer true")],
    )
"""


def _run_with_exceptions(write_modules, tmp_path: Path) -> archetype.Report:
    _api_db_project(write_modules, tmp_path)
    write_modules(tmp_path, {"myapp.web.page": ""})
    (tmp_path / "architecture.py").write_text(_RULES_WITH_EXCEPTIONS, encoding="utf-8")
    return archetype.run(tmp_path)


def test_run_attaches_allowed_imports_and_warns_on_stale_exceptions(
    write_modules, tmp_path: Path
) -> None:
    report = _run_with_exceptions(write_modules, tmp_path)
    allowed_rule, stale_rule = report.results

    assert allowed_rule.passed and not allowed_rule.warned
    assert [a.module for a in allowed_rule.allowed_imports] == [
        "myapp.api.health",
        "myapp.api.users",
    ]
    assert stale_rule.warned
    assert stale_rule.violation_context == [
        "Stale exception: Allow('myapp.api.health', 'myapp.web') matches no import "
        "this rule reports. Remove it."
    ]
    assert stale_rule.allowed_imports == []


def _allowed_result() -> RuleResult:
    return RuleResult(
        name="api-must-not-import-db",
        passed=True,
        allowed_imports=[
            AllowedImport(
                module="myapp.api.health",
                target="myapp.db.ping",
                file=Path("myapp/api/health.py"),
                line=3,
                reason=REASON,
            )
        ],
    )


def test_text_report_lists_allowed_imports_with_their_reason() -> None:
    text = format_results([_allowed_result()])

    assert "    allowed: myapp/api/health.py:3 myapp.api.health -> myapp.db.ping" in text
    assert f"        reason: {REASON}" in text


def test_quiet_text_report_leaves_allowed_imports_out() -> None:
    assert "allowed:" not in format_results([_allowed_result()], quiet=True)


def test_json_report_lists_allowed_imports() -> None:
    payload = format_results_json([_allowed_result()])

    assert payload["rules"][0]["allowed"] == [  # type: ignore[index]
        {
            "module": "myapp.api.health",
            "file": "myapp/api/health.py",
            "line": 3,
            "target": "myapp.db.ping",
            "reason": REASON,
        }
    ]


def test_sarif_report_marks_allowed_imports_as_suppressed(tmp_path: Path) -> None:
    payload = format_results_sarif([_allowed_result()], project_root=tmp_path)

    [result] = payload["runs"][0]["results"]  # type: ignore[index]
    assert result["suppressions"] == [
        {"kind": "inSource", "status": "accepted", "justification": REASON}
    ]
    assert result["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "myapp/api/health.py"},
        "region": {"startLine": 3},
    }

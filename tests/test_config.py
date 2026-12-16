"""Tests for configuration loading from archetype.toml and pyproject.toml."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from archetype.check import cli
from archetype.config import load_check_config


@pytest.mark.parametrize(
    "table",
    [
        "tool.archetype",
        "tool.archetype.check",
        "tool.archetype.defaults",
        "tool.archetype.defaults.check",
    ],
)
def test_packages_is_a_known_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], table: str
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        f'[{table}]\npackages = ["lib/myapp"]\n', encoding="utf-8"
    )

    assert load_check_config(tmp_path).packages == ["myapp"]
    assert capsys.readouterr().err == ""


def test_unknown_key_in_tool_archetype_warns_with_suggestion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype]\nexclud = ["legacy"]\n',
        encoding="utf-8",
    )

    load_check_config(tmp_path)

    err = capsys.readouterr().err
    assert (
        "Warning: unknown key 'exclud' in [tool.archetype]. "
        "Did you mean 'exclude'?" in err
    )


def test_unknown_keys_in_tool_archetype_check_warn_with_suggestions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype.check]\nexclud = ["legacy"]\nfromat = "json"\n',
        encoding="utf-8",
    )

    load_check_config(tmp_path)

    err = capsys.readouterr().err
    assert (
        "Warning: unknown key 'exclud' in [tool.archetype.check]. "
        "Did you mean 'exclude'?" in err
    )
    assert (
        "Warning: unknown key 'fromat' in [tool.archetype.check]. "
        "Did you mean 'format'?" in err
    )


def test_unknown_key_in_archetype_toml_warns_with_suggestion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "archetype.toml").write_text('fromat = "json"\n', encoding="utf-8")

    load_check_config(tmp_path)

    err = capsys.readouterr().err
    assert (
        "Warning: unknown key 'fromat' in archetype.toml. "
        "Did you mean 'format'?" in err
    )


def test_unknown_key_in_defaults_warns_with_subtable_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "archetype.toml").write_text("[defaults]\nworkrs = 3\n", encoding="utf-8")

    load_check_config(tmp_path)

    err = capsys.readouterr().err
    assert (
        "Warning: unknown key 'workrs' in archetype.toml [defaults]. "
        "Did you mean 'workers'?" in err
    )


def test_unknown_key_without_close_match_has_no_suggestion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "archetype.toml").write_text("zzqq = 1\n", encoding="utf-8")

    load_check_config(tmp_path)

    err = capsys.readouterr().err
    assert "Warning: unknown key 'zzqq' in archetype.toml." in err
    assert "Did you mean" not in err


def test_valid_archetype_toml_produces_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "archetype.toml").write_text(
        "\n".join(
            [
                'format = "json"',
                "quiet = true",
                'group = "core"',
                'exclude = ["/vendor/"]',
                "workers = 3",
                "cache = false",
                "include_type_checking_imports = true",
                "",
                "[rules]",
                '"api-not-db" = "warning"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_check_config(tmp_path)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert config.output_format == "json"
    assert config.workers == 3
    assert config.exclude_patterns == ["/vendor/"]
    assert config.rule_policies == {"api-not-db": "warning"}


def test_valid_tool_archetype_check_produces_no_warning_and_applies(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype.check]\nexclude = ["legacy"]\nformat = "json"\nstrict = true\nworkers = 2\n',
        encoding="utf-8",
    )

    config = load_check_config(tmp_path)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert config.exclude_patterns == ["legacy"]
    assert config.output_format == "json"
    assert config.strict is True
    assert config.workers == 2


def test_tool_archetype_check_merges_over_top_level_keys(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.archetype]",
                'format = "json"',
                "workers = 2",
                "",
                "[tool.archetype.check]",
                "strict = true",
                "workers = 4",
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_check_config(tmp_path)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert config.output_format == "json"
    assert config.strict is True
    assert config.workers == 4


def test_tool_archetype_check_top_level_format_and_check_strict_both_apply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.archetype]",
                'format = "json"',
                "",
                "[tool.archetype.check]",
                "strict = true",
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_check_config(tmp_path)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert config.output_format == "json"
    assert config.strict is True


def test_tool_archetype_check_merges_over_top_level_and_defaults(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.archetype]",
                'format = "json"',
                "workers = 2",
                "",
                "[tool.archetype.defaults]",
                "quiet = true",
                "workers = 3",
                "",
                "[tool.archetype.check]",
                "strict = true",
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_check_config(tmp_path)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    # Top-level format survives both subtables; defaults override the
    # top-level workers value; [check] adds strict without dropping either.
    assert config.output_format == "json"
    assert config.quiet is True
    assert config.workers == 3
    assert config.strict is True


def test_defaults_check_table_still_applies_without_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.archetype.defaults.check]\nstrict = true\n", encoding="utf-8"
    )

    config = load_check_config(tmp_path)

    assert capsys.readouterr().err == ""
    assert config.strict is True


def test_top_level_check_overrides_defaults_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "archetype.toml").write_text(
        "\n".join(
            [
                "[defaults]",
                "workers = 2",
                "",
                "[defaults.check]",
                "strict = true",
                "workers = 3",
                "",
                "[check]",
                "strict = false",
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_check_config(tmp_path)

    assert capsys.readouterr().err == ""
    assert config.workers == 3
    assert config.strict is False


def test_unknown_key_in_defaults_check_warns_with_subtable_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.archetype.defaults.check]\nstrct = true\n", encoding="utf-8"
    )

    load_check_config(tmp_path)

    assert (
        "Warning: unknown key 'strct' in [tool.archetype.defaults.check]. "
        "Did you mean 'strict'?" in capsys.readouterr().err
    )


def test_defaults_check_that_is_not_a_table_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "archetype.toml").write_text(
        "[defaults]\ncheck = true\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="'defaults.check': expected a TOML table"):
        load_check_config(tmp_path)


def test_cli_check_warns_about_unknown_key(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                "@rule('app-no-db')",
                "def _rule() -> None:",
                "    imports('pkg.app').must_not_import('pkg.db')",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[tool.archetype.check]\nexclud = ["legacy"]\nfromat = "json"\n',
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["check", str(tmp_path), "--no-cache"])

    assert result.exit_code == 0
    assert (
        "Warning: unknown key 'exclud' in [tool.archetype.check]. "
        "Did you mean 'exclude'?" in result.output
    )

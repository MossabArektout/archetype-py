"""Literal CLI patterns must reach the command without Click expansion."""

import os
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import click.core
import pytest

from archetype.check import cli


@pytest.mark.parametrize("command", ["check", "graph"])
@pytest.mark.parametrize("matches", [0, 1, 2])
@pytest.mark.parametrize("entry", ["console", "module"])
def test_windows_sys_argv_preserves_exclude_pattern(
    command, matches, entry, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    generated = tmp_path / "gen"
    generated.mkdir()
    for i in range(matches):
        (generated / f"file{i}.py").write_text("", encoding="utf-8")
    captured = {}

    def capture(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(cli.commands[command], "callback", capture)
    monkeypatch.setattr(sys, "argv", ["archetype", command, ".", "--exclude", "gen/*"])
    monkeypatch.setattr(click.core, "os", SimpleNamespace(**{**vars(os), "name": "nt"}))
    expand = Mock(wraps=click.core._expand_args)
    monkeypatch.setattr(click.core, "_expand_args", expand)
    if entry == "module":
        with pytest.raises(SystemExit) as exit_info:
            runpy.run_path(
                str(Path(__file__).resolve().parents[1] / "archetype" / "__main__.py"),
                run_name="__main__",
            )
        assert exit_info.value.code == 0
    else:
        cli.main(standalone_mode=False)
    assert captured["exclude_patterns"] == ("gen/*",)
    expand.assert_not_called()

"""The single project walk behind graph building, and what it must not do."""

from __future__ import annotations

import ast
import os
import subprocess
from pathlib import Path

import pytest

from archetype.analysis import imports as imports_module
from archetype.analysis.cache import compute_file_signatures
from archetype.analysis.imports import build_import_graph, discover_package_roots
from archetype.analysis.source_tree import scan_source_tree


def _write(root: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError:
        pytest.skip("creating symbolic links is not permitted here")


def test_walk_skips_ignored_and_hidden_directories(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/a.py": "",
            "app/notes.txt": "",
            "node_modules/pkg/src/x.py": "",
            ".github/tool.py": "",
            "app/__pycache__/a.py": "",
        },
    )

    tree = scan_source_tree(tmp_path)

    assert [file.parts for file in tree.files] == [("app", "__init__.py"), ("app", "a.py")]
    assert tree.directories == [("app",)]


@pytest.mark.parametrize(
    "folder",
    ["{{ cookiecutter.repo_name }}", "{{cookiecutter.repo_name}}", "{% if docs %}docs{% endif %}"],
)
def test_walk_skips_template_directories(tmp_path: Path, folder: str) -> None:
    _write(tmp_path, {"app/a.py": "", f"app/{folder}/src/x.py": "", f"{folder}/y.py": ""})

    tree = scan_source_tree(tmp_path)

    assert [file.parts for file in tree.files] == [("app", "a.py")]
    assert tree.directories == [("app",)]


def test_walk_keeps_other_directories_that_are_not_identifiers(tmp_path: Path) -> None:
    _write(tmp_path, {"opentelemetry-api/src/a.py": "", "{single}/b.py": ""})

    files = {file.parts for file in scan_source_tree(tmp_path).files}

    assert files == {("opentelemetry-api", "src", "a.py"), ("{single}", "b.py")}


def test_files_under_returns_only_that_directory(tmp_path: Path) -> None:
    _write(tmp_path, {"a/x.py": "", "a/b/y.py": "", "ab/z.py": "", "c.py": ""})
    tree = scan_source_tree(tmp_path)

    files = tree.files_under(tmp_path.resolve() / "a")

    assert files is not None
    assert {file.parts for file in files} == {("x.py",), ("b", "y.py")}
    assert tree.files_under(tmp_path.resolve().parent) is None


def test_directory_named_like_a_module_is_not_read_as_a_file(tmp_path: Path) -> None:
    _write(tmp_path, {"app/__init__.py": "", "app/odd.py/inner.py": "import os\n"})

    graph = build_import_graph(tmp_path)

    assert "app" in graph


def test_linked_file_keeps_its_module_name_and_reports_the_real_file(tmp_path: Path) -> None:
    _write(tmp_path, {"app/__init__.py": "", "app/b.py": "", "shared/real.py": "import app.b\n"})
    _symlink(tmp_path / "app" / "linked.py", tmp_path / "shared" / "real.py")

    graph = build_import_graph(tmp_path, packages=["app"])

    assert graph.edges["app.linked", "app.b"]["file"] == str(
        (tmp_path / "shared" / "real.py").resolve()
    )


def test_linked_src_outside_the_project_is_still_a_package_root(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _write(tmp_path / "elsewhere", {"app/__init__.py": "", "app/a.py": "import app.b\n", "app/b.py": ""})
    _symlink(project / "src", tmp_path / "elsewhere", directory=True)

    assert discover_package_roots(project) == [(tmp_path / "elsewhere").resolve()]
    assert build_import_graph(project, packages=["app"]).has_edge("app.a", "app.b")


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_junction_to_a_parent_directory_does_not_loop(tmp_path: Path) -> None:
    _write(tmp_path, {"app/__init__.py": "", "app/a.py": ""})
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(tmp_path / "app" / "loop"), str(tmp_path)],
        check=True,
        capture_output=True,
    )

    assert len(scan_source_tree(tmp_path).files) == 2


def test_building_the_graph_does_not_resolve_a_path_per_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolving is a system call: once per import made the build 10 times slower than parsing."""
    files = {f"app/m{index}.py": "" for index in range(40)}
    imports = "".join(f"import app.m{index}\n" for index in range(40))
    _write(tmp_path, {**files, "app/__init__.py": "", "app/main.py": imports})
    calls = 0
    resolve = Path.resolve

    def counting_resolve(self: Path, strict: bool = False) -> Path:
        nonlocal calls
        calls += 1
        return resolve(self, strict)

    monkeypatch.setattr(Path, "resolve", counting_resolve)
    graph = build_import_graph(tmp_path, packages=["app"], exclude_patterns=["generated"])

    assert graph.out_degree("app.main") == 40
    assert calls < 20


def test_imports_are_found_in_every_kind_of_block() -> None:
    tree = ast.parse(
        "try:\n    import a\n"
        "except ValueError:\n    import b\n"
        "else:\n    import c\n"
        "finally:\n    import d\n"
        "try:\n    pass\nexcept* OSError:\n    import e\n"
        "match x:\n    case 1:\n        import f\n"
        "with x:\n    import g\n"
        "for _ in x:\n    import h\nelse:\n    import i\n"
        "while x:\n    import j\n"
        "class K:\n    import k\n    def method(self):\n        import l\n"
        "async def run():\n    async with x:\n        import m\n"
        "key = lambda: 0\n"
    )

    found = {
        node.names[0].name: kind for node, kind in imports_module._iter_import_nodes(tree)
    }

    assert "".join(found) == "abcdefghijklm"
    assert {name for name, kind in found.items() if kind == "lazy"} == {"l", "m"}


def test_signatures_cover_a_project_inside_a_venv_folder(tmp_path: Path) -> None:
    project = tmp_path / "venv" / "project"
    _write(project, {"app/a.py": "", "node_modules/pkg/b.py": ""})

    signed = [name for name in compute_file_signatures(project) if name.endswith(".py")]

    assert signed == [str((project / "app" / "a.py").resolve())]

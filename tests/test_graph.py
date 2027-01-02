"""Tests for import graph construction."""

import json
import os
from pathlib import Path
from unittest.mock import Mock, PropertyMock

import pytest

import archetype.analysis.cache as cache_module
import archetype.dsl.query as query_module
import archetype.project as project_module
from archetype.analysis.cache import get_cache_path
from archetype.analysis.imports import (
    ImportGraphBuildError,
    build_import_graph,
    discover_package_roots,
    resolve_module_file,
)


def _fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "simple_project"


def _namespace_fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "namespace_project"


def _monorepo_fixture_root() -> Path:
    return Path(__file__).parent / "fixtures" / "monorepo_project"


def test_graph_contains_expected_module_nodes() -> None:
    graph = build_import_graph(_fixture_root())
    expected_nodes = {
        "simple_project.main",
        "simple_project.api",
        "simple_project.services",
        "simple_project.db",
    }
    assert expected_nodes.issubset(set(graph.nodes))


def test_graph_contains_deliberate_api_to_db_violation_edge() -> None:
    graph = build_import_graph(_fixture_root())
    assert graph.has_edge("simple_project.api", "simple_project.db")


def test_db_module_has_no_outgoing_edges() -> None:
    graph = build_import_graph(_fixture_root())
    assert graph.out_degree("simple_project.db") == 0


def test_graph_excludes_stdlib_and_third_party_modules() -> None:
    graph = build_import_graph(_fixture_root())
    assert all(node.split(".", maxsplit=1)[0] == "simple_project" for node in graph.nodes)


def test_graph_stores_import_line_number_on_edge() -> None:
    graph = build_import_graph(_fixture_root())

    edge_data = graph.get_edge_data("simple_project.api", "simple_project.db")

    assert edge_data is not None
    assert edge_data["line"] == 7


def test_graph_excludes_paths_by_directory_pattern(tmp_path: Path) -> None:
    app_pkg = tmp_path / "app"
    vendor_pkg = tmp_path / "vendor"
    migrations_pkg = app_pkg / "migrations"
    app_pkg.mkdir(parents=True)
    vendor_pkg.mkdir(parents=True)
    migrations_pkg.mkdir(parents=True)
    (app_pkg / "__init__.py").write_text("", encoding="utf-8")
    (vendor_pkg / "__init__.py").write_text("", encoding="utf-8")
    (migrations_pkg / "__init__.py").write_text("", encoding="utf-8")
    (vendor_pkg / "helpers.py").write_text("VALUE = 1\n", encoding="utf-8")
    (migrations_pkg / "seed.py").write_text("from app import db\n", encoding="utf-8")
    (app_pkg / "db.py").write_text("", encoding="utf-8")
    (app_pkg / "api.py").write_text("from vendor import helpers\n", encoding="utf-8")

    included_graph = build_import_graph(tmp_path, packages=["app", "vendor"])
    excluded_graph = build_import_graph(
        tmp_path,
        exclude_patterns=("/vendor/", "migrations/"),
        packages=["app", "vendor"],
    )

    assert "vendor.helpers" in included_graph.nodes
    assert "app.migrations.seed" in included_graph.nodes
    assert "vendor.helpers" not in excluded_graph.nodes
    assert "app.migrations.seed" not in excluded_graph.nodes


def test_graph_stores_absolute_source_file_path_on_edge() -> None:
    graph = build_import_graph(_fixture_root())

    edge_data = graph.get_edge_data("simple_project.api", "simple_project.db")
    expected_file = (_fixture_root() / "simple_project" / "api.py").resolve()

    assert edge_data is not None
    assert Path(edge_data["file"]).is_absolute()
    assert Path(edge_data["file"]) == expected_file


def test_build_import_graph_reports_invalid_python_source(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    invalid_file = package / "broken.py"
    invalid_file.write_text("def broken(:\n    pass\n", encoding="utf-8")

    try:
        build_import_graph(tmp_path)
    except ImportGraphBuildError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected invalid Python source to fail graph building.")

    assert f"failed to parse {invalid_file}" in message
    assert "invalid syntax" in message
    assert "line 1" in message
    # Syntax from a newer Python is the usual cause, so the error says which
    # Python read the file and what to do about it.
    assert "archetype reads code with the Python it runs on" in message
    assert "run archetype with that Python version" in message


@pytest.mark.parametrize(
    ("layout", "relative"),
    [("flat", "app/legacy.py"), ("src", "src/app/legacy.py"), ("flat", "app/old scripts/legacy.py")],
)
def test_parse_error_suggests_an_exclude_pattern_that_works(
    tmp_path: Path, layout: str, relative: str
) -> None:
    """Regression: one Python 2 file stopped the run, and nothing said how to leave it out."""
    analysis_root = tmp_path / "src" if layout == "src" else tmp_path
    package = analysis_root / "app"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    legacy = tmp_path / relative
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text('print "python 2"\n', encoding="utf-8")
    extra = {"project_root_override": tmp_path} if layout == "src" else {}

    with pytest.raises(ImportGraphBuildError) as excinfo:
        build_import_graph(analysis_root, **extra)

    message = str(excinfo.value)
    argument = f'"{relative}"' if " " in relative else relative
    assert f"--exclude {argument} on the command line" in message
    assert f'exclude = ["{relative}"] in archetype.toml or [tool.archetype]' in message

    graph = build_import_graph(analysis_root, exclude_patterns=[relative], **extra)
    assert "app" in graph.nodes


def test_build_import_graph_reports_rules_file_syntax_error_without_version_hint(
    tmp_path: Path,
) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    rules_file = tmp_path / "architecture.py"
    rules_file.write_text(
        "from archetype import rule\n\ndef r(:\n    pass\n",
        encoding="utf-8",
    )

    # The root architecture.py is the rules file, not a project module, so
    # graph building skips it rather than parsing it as application code.
    graph = build_import_graph(tmp_path)
    assert "architecture" not in graph.nodes

    # When archetype check executes the broken rules file, its syntax error is
    # formatted without the newer-Python version hint.
    from archetype.analysis.imports import format_rules_syntax_error

    try:
        compile(rules_file.read_text(encoding="utf-8"), str(rules_file), "exec")
    except SyntaxError as exc:
        message = format_rules_syntax_error(rules_file, exc)
    else:
        raise AssertionError("Expected rules file to have a syntax error.")

    assert message == "architecture.py has a syntax error on line 3, column 7: invalid syntax"
    assert "archetype reads code with the Python it runs on" not in message
    assert "newer Python" not in message


def test_build_import_graph_keeps_version_hint_for_package_module_named_architecture(
    tmp_path: Path,
) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    module_file = package / "architecture.py"
    module_file.write_text("def broken(:\n    pass\n", encoding="utf-8")

    try:
        build_import_graph(tmp_path)
    except ImportGraphBuildError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected invalid package module to fail graph building.")

    assert f"failed to parse {module_file}" in message
    assert "archetype reads code with the Python it runs on" in message
    assert "run archetype with that Python version" in message


def test_build_import_graph_skips_hidden_directories(tmp_path: Path) -> None:
    package = tmp_path / "myapp"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "core.py").write_text("", encoding="utf-8")
    # Tool folders such as .semgrep or .github/scripts hold scripts, not
    # modules: a name starting with a dot cannot be imported.
    for hidden in (".semgrep/rules", ".github/scripts", "myapp/.cache"):
        folder = tmp_path / hidden
        folder.mkdir(parents=True)
        (folder / "__init__.py").write_text("", encoding="utf-8")
        (folder / "check.py").write_text("import myapp.core\n", encoding="utf-8")

    graph = build_import_graph(tmp_path)

    assert set(graph.nodes) == {"myapp", "myapp.core"}


def test_build_import_graph_skips_template_directories(tmp_path: Path) -> None:
    template = tmp_path / "shop" / "templates" / "{{ cookiecutter.repo_name }}"
    template.mkdir(parents=True)
    (tmp_path / "shop" / "__init__.py").write_text("", encoding="utf-8")
    (template / "conf.py").write_text(
        "import {{ cookiecutter.python_package }}\n", encoding="utf-8"
    )

    graph = build_import_graph(tmp_path)

    assert set(graph.nodes) == {"shop"}


def test_build_import_graph_analyzes_a_project_inside_a_hidden_directory(tmp_path: Path) -> None:
    project = tmp_path / ".local" / "project"
    package = project / "myapp"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from myapp import db\n", encoding="utf-8")
    (package / "db.py").write_text("", encoding="utf-8")

    graph = build_import_graph(project)

    assert graph.has_edge("myapp.api", "myapp.db")


def test_build_import_graph_reports_invalid_file_encoding(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    unreadable_file = package / "bad_encoding.py"
    unreadable_file.write_bytes(b"\xff")

    try:
        build_import_graph(tmp_path)
    except ImportGraphBuildError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected invalid file encoding to fail graph building.")

    assert f"failed to parse {unreadable_file}" in message
    assert "line 1" in message


def test_graph_supports_namespace_package_without_init_files() -> None:
    graph = build_import_graph(_namespace_fixture_root())

    assert "company.payments.api" in graph.nodes
    assert "company.shared.utils" in graph.nodes
    assert graph.has_edge("company.payments.api", "company.shared.utils")


def test_discover_package_roots_supports_monorepo_nested_src_layout() -> None:
    roots = discover_package_roots(_monorepo_fixture_root())
    root_paths = {root.resolve() for root in roots}
    monorepo_root = _monorepo_fixture_root().resolve()

    assert monorepo_root / "services" / "billing" / "src" in root_paths
    assert monorepo_root / "libs" / "shared" / "src" in root_paths


def test_graph_supports_monorepo_multi_root_package_detection() -> None:
    graph = build_import_graph(_monorepo_fixture_root())

    assert "acme.billing.api" in graph.nodes
    assert "acme.shared.utils" in graph.nodes
    assert graph.has_edge("acme.billing.api", "acme.shared.utils")


def test_discover_package_roots_preserves_flat_layout_behavior() -> None:
    roots = discover_package_roots(_fixture_root())

    assert roots == [_fixture_root().resolve()]


def test_discover_package_roots_preserves_src_layout_behavior(tmp_path: Path) -> None:
    src_pkg = tmp_path / "src" / "myapp"
    src_pkg.mkdir(parents=True)
    (src_pkg / "__init__.py").write_text("", encoding="utf-8")
    (src_pkg / "api.py").write_text("from myapp import services\n", encoding="utf-8")
    (src_pkg / "services.py").write_text("", encoding="utf-8")

    roots = discover_package_roots(tmp_path)

    assert roots == [(tmp_path / "src").resolve()]


def _make_tmp_project(tmp_path: Path) -> Path:
    project_root = tmp_path / "project"
    package = project_root / "app"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "api.py").write_text("from app import services\n", encoding="utf-8")
    (package / "services.py").write_text("from app import db\n", encoding="utf-8")
    (package / "db.py").write_text("", encoding="utf-8")
    return project_root


@pytest.fixture
def installed_analyzer(tmp_path: Path, monkeypatch) -> Mock:
    install_root = tmp_path / "installed"
    monkeypatch.setattr(cache_module, "__file__", str(install_root / "archetype/analysis/cache.py"))
    installed = Mock(version="1.2.3", locate_file=install_root.joinpath)
    monkeypatch.setattr(cache_module, "distribution", lambda name: {"archetype-py": installed}[name])
    return installed


@pytest.fixture
def versioned_signatures(tmp_path: Path, installed_analyzer):
    return cache_module.compute_file_signatures(tmp_path)


def test_cache_signatures_include_analyzer_version(versioned_signatures) -> None:
    assert versioned_signatures["__archetype_version__"] == "1.2.3"


def test_cache_rejects_signatures_without_analyzer_version(versioned_signatures) -> None:
    legacy = versioned_signatures.copy()
    del legacy["__archetype_version__"]

    assert not cache_module.is_cache_valid(legacy, versioned_signatures)


def test_cache_rejects_different_analyzer_version(
    tmp_path: Path, installed_analyzer, versioned_signatures
) -> None:
    installed_analyzer.version = "1.2.4"
    current = cache_module.compute_file_signatures(tmp_path)

    assert not cache_module.is_cache_valid(versioned_signatures, current)


def test_cache_rejects_a_rewrite_the_mtime_cannot_show(tmp_path: Path) -> None:
    source = tmp_path / "pkg" / "a.py"
    source.parent.mkdir()
    source.write_text("import pkg.b\n", encoding="utf-8")
    before = cache_module.compute_file_signatures(tmp_path)

    stat = source.stat()
    source.write_text("import pkg.c\n", encoding="utf-8")
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    after = cache_module.compute_file_signatures(tmp_path)
    assert not cache_module.is_cache_valid(before, after)


def test_load_project_sees_a_rewrite_that_kept_the_mtime(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "b.py").write_text("X = 1\n", encoding="utf-8")
    (package / "c.py").write_text("Y = 2\n", encoding="utf-8")
    source = package / "a.py"
    source.write_text("import pkg.b\n", encoding="utf-8")

    first = query_module.load_project(tmp_path)
    assert ("pkg.a", "pkg.b") in first.graph.edges()

    stat = source.stat()
    source.write_text("import pkg.c\n", encoding="utf-8")
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    second = query_module.load_project(tmp_path)
    assert ("pkg.a", "pkg.c") in second.graph.edges()


def test_cache_accepts_matching_signatures(tmp_path: Path, versioned_signatures) -> None:
    assert cache_module.is_cache_valid(
        versioned_signatures, cache_module.compute_file_signatures(tmp_path)
    )


def test_cache_signatures_handle_missing_package_metadata(tmp_path: Path, monkeypatch) -> None:
    def missing_version(name: str) -> str:
        raise cache_module.PackageNotFoundError(name)

    monkeypatch.setattr(cache_module, "distribution", missing_version)
    source_root = tmp_path / "source"
    monkeypatch.setattr(cache_module, "__file__", str(source_root / "archetype/analysis/cache.py"))
    project_root = tmp_path / "target"
    project_root.mkdir()

    unknown = cache_module.compute_file_signatures(project_root)
    assert unknown["__archetype_version__"] is None
    assert not cache_module.is_cache_valid(unknown, unknown.copy())

    source_root.mkdir()
    (source_root / "pyproject.toml").write_text(
        '[project]\nname = "archetype-py"\nversion = "1.2.3"\n', encoding="utf-8"
    )
    current = cache_module.compute_file_signatures(project_root)
    assert current["__archetype_version__"] == "1.2.3"
    assert not cache_module.is_cache_valid(unknown, current)


def test_cache_uses_imported_checkout_version(
    tmp_path: Path, monkeypatch, installed_analyzer
) -> None:
    source_root = tmp_path / "checkout"
    monkeypatch.setattr(cache_module, "__file__", str(source_root / "archetype/analysis/cache.py"))

    assert cache_module.compute_file_signatures(tmp_path)["__archetype_version__"] is None

    source_root.mkdir()
    pyproject = source_root / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "archetype-py"\nversion = "1.2.4"\n', encoding="utf-8"
    )
    assert cache_module.compute_file_signatures(tmp_path)["__archetype_version__"] == "1.2.4"

    pyproject.write_text("[project\n", encoding="utf-8")
    assert cache_module.compute_file_signatures(tmp_path)["__archetype_version__"] is None


@pytest.mark.parametrize("version", [None, "", "  ", KeyError("Version"), TypeError()])
def test_cache_rejects_unusable_installed_version(
    tmp_path: Path, installed_analyzer, version
) -> None:
    if isinstance(version, Exception):
        type(installed_analyzer).version = PropertyMock(side_effect=version)
    else:
        installed_analyzer.version = version

    signatures = cache_module.compute_file_signatures(tmp_path)
    assert signatures["__archetype_version__"] is None
    assert not cache_module.is_cache_valid(signatures, signatures.copy())


def test_cache_rejects_different_graph_format(
    tmp_path: Path, monkeypatch, versioned_signatures
) -> None:
    monkeypatch.setattr(cache_module, "GRAPH_FORMAT_VERSION", cache_module.GRAPH_FORMAT_VERSION + 1)
    current = cache_module.compute_file_signatures(tmp_path)

    assert not cache_module.is_cache_valid(versioned_signatures, current)


def test_load_project_uses_cached_graph_when_files_unchanged(
    tmp_path: Path, monkeypatch
) -> None:
    project_root = _make_tmp_project(tmp_path)
    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root)
    query_module.load_project(project_root)

    assert build_calls == 1


def test_load_project_rebuilds_when_file_timestamp_changes(
    tmp_path: Path, monkeypatch
) -> None:
    project_root = _make_tmp_project(tmp_path)
    target_file = project_root / "app" / "services.py"
    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root)

    current_mtime = target_file.stat().st_mtime
    os.utime(target_file, (current_mtime + 10.0, current_mtime + 10.0))
    query_module.load_project(project_root)

    assert build_calls == 2


def test_load_project_rebuilds_when_new_python_file_is_added(
    tmp_path: Path, monkeypatch
) -> None:
    project_root = _make_tmp_project(tmp_path)
    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root)
    (project_root / "app" / "new_module.py").write_text("VALUE = 1\n", encoding="utf-8")
    query_module.load_project(project_root)

    assert build_calls == 2


def test_load_project_ignores_corrupted_cache_and_rebuilds(
    tmp_path: Path, monkeypatch
) -> None:
    project_root = _make_tmp_project(tmp_path)
    get_cache_path(project_root).parent.mkdir()
    get_cache_path(project_root).write_bytes(b"corrupted")

    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root)

    assert build_calls == 1


def test_json_cache_round_trips_graph_and_signatures(tmp_path: Path) -> None:
    project_root = _make_tmp_project(tmp_path)
    api = project_root / "app" / "api.py"
    api.write_text(
        "from app import services\n"
        "import os\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from app import db\n"
        "def lazy_import():\n"
        "    from app import services\n",
        encoding="utf-8",
    )
    (project_root / "app" / "isolated.py").write_text("", encoding="utf-8")
    graph = build_import_graph(project_root)
    assert graph.degree("app.isolated") == 0
    assert graph.has_edge("app.api", "app.db")
    assert graph.graph["external_imports"]["app.api"]["os"]["sites"]
    # Preserve graph-level diagnostics as well as import sites on edges.
    graph.graph["misrooted_imports"] = {
        "old.services": {
            "local": "app.services",
            "import_root": str(project_root),
            "sites": [{"module": "app.api", "file": str(api), "line": 1}],
        }
    }
    graph.nodes["app.isolated"]["label"] = "isolated metadata"
    signatures = cache_module.compute_file_signatures(project_root)

    cache_module.save_cached_graph(project_root, graph, signatures)

    cache_path = get_cache_path(project_root)
    assert cache_path.name == "graph.json"
    payload = json.loads(cache_path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    loaded, loaded_signatures = cache_module.load_cached_graph(project_root)
    assert loaded is not None
    assert loaded.is_directed() and not loaded.is_multigraph()
    assert loaded.graph == graph.graph
    assert list(loaded.nodes(data=True)) == list(graph.nodes(data=True))
    assert list(loaded.edges(data=True)) == list(graph.edges(data=True))
    assert loaded_signatures == signatures


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version", 999),
        ("version", True),
        ("signatures", []),
        ("signatures", {"bad": {}}),
        ("signatures", {"bad": float("nan")}),
        ("signatures", {"bad": True}),
        ("graph", []),
        ("graph", {"external_imports": {"app.api": []}}),
        ("graph", {"misrooted_imports": {"old.services": {"sites": []}}}),
        ("nodes", [["app.api", []]]),
        ("nodes", [["app.api", {}], ["app.api", {}]]),
        ("edges", [["app.api", "missing", {}]]),
        ("edges", [["app.api", "app.services", {"sites": ["invalid"]}]]),
        ("edges", [["app.api", "app.services", {"line": "invalid"}]]),
        ("edges", [["app.api", "app.services", {}], ["app.api", "app.services", {}]]),
    ],
)
def test_json_cache_rejects_invalid_payload(tmp_path: Path, field, value) -> None:
    project_root = _make_tmp_project(tmp_path)
    graph = build_import_graph(project_root)
    signatures = cache_module.compute_file_signatures(project_root)
    cache_module.save_cached_graph(project_root, graph, signatures)
    cache_path = get_cache_path(project_root)
    payload = json.loads(cache_path.read_text(encoding="utf-8"))

    payload[field] = value
    cache_path.write_text(json.dumps(payload), encoding="utf-8")

    assert cache_module.load_cached_graph(project_root) == (None, None)


def test_json_cache_ignores_legacy_pickle_without_opening_it(
    tmp_path: Path, monkeypatch
) -> None:
    project_root = _make_tmp_project(tmp_path)
    cache_path = get_cache_path(project_root)
    cache_path.parent.mkdir()
    legacy = cache_path.parent / "graph.pickle"
    legacy.write_bytes(b"legacy cache must not be opened")
    opened_legacy = []
    original_open = Path.open

    def guarded_open(path, *args, **kwargs):
        if path == legacy:
            opened_legacy.append(path)
            raise AssertionError("Legacy cache was opened")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_open)
    build_calls = 0
    original_build = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original_build(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    first = query_module.load_project(project_root)
    second = query_module.load_project(project_root)

    assert first.graph.number_of_nodes() > 0
    assert set(first.graph.edges) == set(second.graph.edges)
    assert build_calls == 1
    assert not opened_legacy
    assert cache_path.is_file()


def test_load_project_no_cache_always_rebuilds(tmp_path: Path, monkeypatch) -> None:
    project_root = _make_tmp_project(tmp_path)
    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root)
    query_module.load_project(project_root, no_cache=True)

    assert build_calls == 2


def test_load_project_rebuilds_when_exclusion_patterns_change(
    tmp_path: Path, monkeypatch
) -> None:
    project_root = _make_tmp_project(tmp_path)
    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root, exclude_patterns=("/vendor/",))
    query_module.load_project(project_root, exclude_patterns=("/migrations/",))

    assert build_calls == 2


def _snapshot(root: Path) -> dict[str, bytes]:
    """Every file outside the cache directory, with its bytes."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".archetype_cache" not in path.parts
    }


@pytest.mark.parametrize("existing_gitignore", [None, "node_modules/\n", "# no newline"])
def test_load_project_never_touches_project_files(
    tmp_path: Path, existing_gitignore: str | None
) -> None:
    """Regression: building the cache used to create or append to .gitignore."""
    project_root = _make_tmp_project(tmp_path)
    if existing_gitignore is not None:
        (project_root / ".gitignore").write_text(existing_gitignore, encoding="utf-8")
    before = _snapshot(project_root)

    query_module.load_project(project_root)
    query_module.load_project(project_root)

    assert _snapshot(project_root) == before


def test_cache_directory_ignores_itself(tmp_path: Path) -> None:
    project_root = _make_tmp_project(tmp_path)

    query_module.load_project(project_root)

    cache_dir = project_root / ".archetype_cache"
    assert cache_dir.is_dir()
    assert get_cache_path(project_root).parent == cache_dir
    assert get_cache_path(project_root).is_file()
    assert (cache_dir / ".gitignore").read_text(encoding="utf-8").splitlines()[-1] == "*"
    assert (cache_dir / "CACHEDIR.TAG").read_text(encoding="utf-8").startswith(
        "Signature: 8a477f597d28d172789f06886806bc55"
    )


def test_legacy_cache_file_is_replaced_by_the_cache_directory(
    tmp_path: Path, monkeypatch
) -> None:
    """A .archetype_cache *file* left by an older version must not break caching."""
    project_root = _make_tmp_project(tmp_path)
    (project_root / ".archetype_cache").write_bytes(b"old pickle from 0.7")
    build_calls = 0
    original = project_module.build_import_graph

    def counting_build(root: Path, *, exclude_patterns=None, packages=None):
        nonlocal build_calls
        build_calls += 1
        return original(root, exclude_patterns=exclude_patterns, packages=packages)

    monkeypatch.setattr(project_module, "build_import_graph", counting_build)

    query_module.load_project(project_root)
    query_module.load_project(project_root)

    assert (project_root / ".archetype_cache").is_dir()
    assert build_calls == 1


def test_unwritable_cache_location_does_not_fail_the_run(tmp_path: Path) -> None:
    project_root = _make_tmp_project(tmp_path)
    # The cache file cannot be written: its path is taken by a directory.
    get_cache_path(project_root).mkdir(parents=True)

    project = query_module.load_project(project_root)

    assert project.graph.number_of_nodes() > 0


def _write_mixed_import_project(root: Path) -> None:
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("import database\nVALUE = 1\n", encoding="utf-8")
    (pkg / "child.py").write_text("", encoding="utf-8")
    (root / "database.py").write_text("", encoding="utf-8")


def test_graph_retains_base_package_edge_for_mixed_from_import(tmp_path: Path) -> None:
    _write_mixed_import_project(tmp_path)
    (tmp_path / "consumer.py").write_text("from pkg import child, VALUE\n", encoding="utf-8")

    graph = build_import_graph(
        tmp_path, packages=["pkg", "database", "consumer"]
    )

    assert graph.has_edge("consumer", "pkg.child")
    assert graph.has_edge("consumer", "pkg")
    assert graph.has_edge("pkg", "database")


def test_graph_keeps_submodule_only_from_import_scoped_to_submodule(tmp_path: Path) -> None:
    _write_mixed_import_project(tmp_path)
    (tmp_path / "consumer.py").write_text("from pkg import child\n", encoding="utf-8")

    graph = build_import_graph(
        tmp_path, packages=["pkg", "database", "consumer"]
    )

    assert graph.has_edge("consumer", "pkg.child")
    assert not graph.has_edge("consumer", "pkg")


def test_graph_retains_base_package_edge_for_name_only_from_import(tmp_path: Path) -> None:
    _write_mixed_import_project(tmp_path)
    (tmp_path / "consumer.py").write_text("from pkg import VALUE\n", encoding="utf-8")

    graph = build_import_graph(
        tmp_path, packages=["pkg", "database", "consumer"]
    )

    assert graph.has_edge("consumer", "pkg")
    assert not graph.has_edge("consumer", "pkg.child")


def test_graph_retains_base_package_edge_for_star_from_import(tmp_path: Path) -> None:
    _write_mixed_import_project(tmp_path)
    (tmp_path / "consumer.py").write_text("from pkg import *\n", encoding="utf-8")

    graph = build_import_graph(
        tmp_path, packages=["pkg", "database", "consumer"]
    )

    assert graph.has_edge("consumer", "pkg")


def test_graph_treats_init_as_an_ordinary_module(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from . import exports\n", encoding="utf-8")
    (pkg / "init.py").write_text("from . import sibling\n", encoding="utf-8")
    (pkg / "exports.py").write_text("", encoding="utf-8")
    (pkg / "sibling.py").write_text("", encoding="utf-8")
    (tmp_path / "direct.py").write_text("import pkg.init\n", encoding="utf-8")
    (tmp_path / "from_import.py").write_text("from pkg import init\n", encoding="utf-8")

    graph = build_import_graph(
        tmp_path, packages=["pkg", "direct", "from_import"]
    )

    assert graph.has_edge("direct", "pkg.init")
    assert graph.has_edge("from_import", "pkg.init")
    assert not graph.has_edge("from_import", "pkg")
    assert graph.has_edge("pkg.init", "pkg.sibling")
    assert not graph.has_edge("pkg", "pkg.sibling")
    assert graph.has_edge("pkg", "pkg.exports")
    assert not graph.has_node("pkg.__init__")


def test_resolve_module_file_distinguishes_init_from_package_initializer(
    tmp_path: Path,
) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    module = pkg / "init.py"
    module.write_text("", encoding="utf-8")

    assert resolve_module_file("pkg.init", tmp_path) == module
    assert resolve_module_file("pkg", tmp_path) is None

    initializer = pkg / "__init__.py"
    initializer.write_text("", encoding="utf-8")

    assert resolve_module_file("pkg", tmp_path) == initializer
    assert resolve_module_file("pkg.init", tmp_path) == module


def test_graph_keeps_submodule_only_imports_out_of_the_package(tmp_path: Path) -> None:
    _write_mixed_import_project(tmp_path)
    (tmp_path / "consumer.py").write_text("import pkg.child\n", encoding="utf-8")

    graph = build_import_graph(tmp_path, packages=["pkg", "database", "consumer"])

    # The graph records the imports as written; the package edge belongs to the
    # dependency rules, which know that importing a submodule runs the parent
    # initializers.
    assert graph.has_edge("consumer", "pkg.child")
    assert not graph.has_edge("consumer", "pkg")

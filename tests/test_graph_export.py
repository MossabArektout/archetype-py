from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import networkx as nx
import pytest
from click.testing import CliRunner

from archetype import graph_export
from archetype.analysis.models import Violation
from archetype.check import cli


def _site(file: str, line: int, kind: str = "runtime") -> dict[str, object]:
    return {"file": file, "line": line, "kind": kind}


def _graph(*edges: tuple[str, str], kind: str = "runtime") -> nx.DiGraph:
    graph = nx.DiGraph()
    for index, (source, target) in enumerate(edges, start=1):
        file = "/" + source.replace(".", "/") + ".py"
        graph.add_edge(
            source,
            target,
            file=file,
            line=index,
            kind=kind,
            sites=[_site(file, index, kind)],
        )
    return graph


def _fixture_project(tmp_path: Path) -> Path:
    project_path = tmp_path / "project"
    fixture = Path(__file__).parent / "fixtures" / "simple_project" / "simple_project"
    shutil.copytree(fixture, project_path / "simple_project")
    return project_path


# --- relative_paths ---------------------------------------------------------


def test_relative_paths_makes_files_relative_to_the_project(tmp_path: Path) -> None:
    inside = tmp_path / "pkg" / "a.py"
    graph = nx.DiGraph()
    graph.add_edge(
        "pkg.a",
        "pkg.b",
        file=str(inside),
        line=3,
        kind="runtime",
        sites=[_site(str(inside), 3)],
    )

    result = graph_export.relative_paths(graph, tmp_path)

    assert result.edges["pkg.a", "pkg.b"]["file"] == "pkg/a.py"
    assert result.edges["pkg.a", "pkg.b"]["sites"][0]["file"] == "pkg/a.py"
    # The input graph is left alone.
    assert graph.edges["pkg.a", "pkg.b"]["file"] == str(inside)


def test_relative_paths_keeps_paths_outside_the_project(tmp_path: Path) -> None:
    outside = tmp_path.parent / "elsewhere.py"
    graph = _graph(("a", "b"))
    graph.edges["a", "b"]["sites"] = [_site(str(outside), 1)]

    result = graph_export.relative_paths(graph, tmp_path / "project")

    assert result.edges["a", "b"]["file"] == outside.resolve().as_posix()


# --- focus -------------------------------------------------------------------


def test_focus_keeps_neighbours_in_both_directions() -> None:
    graph = _graph(("app.api", "app.services"), ("app.services", "app.db"), ("app.cli", "app.api"))
    graph.add_node("app.unrelated")

    result = graph_export.focus(graph, ["app.services"], depth=1)

    assert set(result.nodes) == {"app.api", "app.services", "app.db"}
    assert result.nodes["app.services"]["focused"] is True
    assert "focused" not in result.nodes["app.api"]


def test_focus_depth_follows_more_imports() -> None:
    graph = _graph(("a", "b"), ("b", "c"), ("c", "d"))

    assert set(graph_export.focus(graph, ["a"], depth=0).nodes) == {"a"}
    assert set(graph_export.focus(graph, ["a"], depth=2).nodes) == {"a", "b", "c"}
    assert set(graph_export.focus(graph, ["a"], depth=10).nodes) == {"a", "b", "c", "d"}


def test_focus_accepts_wildcards_and_keeps_edges_between_kept_modules() -> None:
    graph = _graph(("app.api.v1", "app.db"), ("app.api.v2", "app.db"), ("app.db", "app.core"))

    result = graph_export.focus(graph, ["app.api.*"], depth=1)

    assert set(result.nodes) == {"app.api.v1", "app.api.v2", "app.db"}
    assert set(result.edges) == {("app.api.v1", "app.db"), ("app.api.v2", "app.db")}


def test_focus_reports_unmatched_pattern_with_suggestions() -> None:
    graph = _graph(("app.services", "app.db"))

    with pytest.raises(graph_export.GraphExportError, match="matches no modules") as excinfo:
        graph_export.focus(graph, ["app.servics"])

    assert "app.services" in str(excinfo.value)


def test_focus_reports_invalid_pattern() -> None:
    with pytest.raises(graph_export.GraphExportError, match="consecutive dots"):
        graph_export.focus(_graph(("a", "b")), ["a..b"])


# --- violations --------------------------------------------------------------


def _violation(module: str, target: str | None, message: str = "") -> Violation:
    return Violation(module=module, file=Path("x.py"), line=1, message=message, target=target)


def test_violation_edges_marks_a_direct_import() -> None:
    graph = _graph(("api", "db"), ("api", "services"))

    edges = graph_export.violation_edges(graph, [_violation("api", "db", "api imports db")])

    assert edges == {("api", "db")}


def test_violation_edges_marks_every_hop_of_a_chain() -> None:
    graph = _graph(("main", "api"), ("api", "tokens"), ("api", "db"))
    chain = _violation("main", "tokens", "main → api → tokens")
    cycle = _violation("a", "b", "a imports b imports a")
    graph.add_edge("a", "b")
    graph.add_edge("b", "a")

    edges = graph_export.violation_edges(graph, [chain, cycle])

    assert edges == {("main", "api"), ("api", "tokens"), ("a", "b"), ("b", "a")}


def test_violation_edges_ignores_imports_not_in_the_graph() -> None:
    graph = _graph(("api", "db"))

    edges = graph_export.violation_edges(
        graph,
        [_violation("api", "elsewhere"), _violation("naming", None, "bad name")],
    )

    assert edges == set()


# --- collapse ----------------------------------------------------------------


def test_collapse_merges_modules_and_counts_imports() -> None:
    graph = _graph(
        ("app.api.views", "app.db.models"),
        ("app.api.forms", "app.db.models"),
        ("app.api.forms", "app.db.session"),
        ("app.api.views", "app.api.forms"),
    )
    graph = graph_export.mark_violations(graph, [("app.api.forms", "app.db.session")])

    result = graph_export.collapse(graph, 2)

    assert set(result.nodes) == {"app.api", "app.db"}
    assert result.nodes["app.api"]["modules"] == 2
    assert result.nodes["app.db"]["modules"] == 2
    assert list(result.edges) == [("app.api", "app.db")]
    edge = result.edges["app.api", "app.db"]
    assert edge["count"] == 3
    assert len(edge["sites"]) == 3
    assert edge["violation"] is True


def test_collapse_keeps_the_strongest_import_kind() -> None:
    graph = _graph(("a.x", "b.y"), kind="type_checking")
    graph.add_edge(
        "a.z", "b.y", file="/a/z.py", line=9, kind="lazy", sites=[_site("/a/z.py", 9, "lazy")]
    )

    edge = graph_export.collapse(graph, 1).edges["a", "b"]

    assert edge["kind"] == "lazy"
    assert (edge["file"], edge["line"]) == ("/a/z.py", 9)


def test_collapse_twice_adds_up_counts() -> None:
    graph = _graph(("a.b.c", "x.y.z"), ("a.b.d", "x.y.z"), ("a.e", "x.w"))

    result = graph_export.collapse(graph_export.collapse(graph, 2), 1)

    assert result.nodes["a"]["modules"] == 3
    assert result.edges["a", "x"]["count"] == 3


def test_collapse_rejects_zero() -> None:
    with pytest.raises(graph_export.GraphExportError):
        graph_export.collapse(_graph(("a", "b")), 0)


# --- formats -----------------------------------------------------------------


def test_format_json_includes_counts_and_violation_flags() -> None:
    graph = graph_export.mark_violations(_graph(("a", "b"), ("b", "c")), [("a", "b")])

    plain = graph_export.format_json(graph)
    flagged = graph_export.format_json(graph, with_violations=True)

    assert plain["schema_version"] == 1
    assert plain["nodes"] == ["a", "b", "c"]
    assert "violation" not in plain["edges"][0]
    assert plain["edges"][0]["count"] == 1
    assert [edge["violation"] for edge in flagged["edges"]] == [True, False]


def test_format_mermaid_labels_counts_and_styles_violations() -> None:
    graph = graph_export.collapse(_graph(("a.x", "b.x"), ("a.y", "b.y"), ("b.x", "c.x")), 1)
    graph = graph_export.mark_violations(graph, [("b", "c")])

    text = graph_export.format_mermaid(graph)

    assert 'm_a["a (2 modules)"]' in text
    assert "m_a -->|2| m_b" in text
    assert "m_b --> m_c" in text
    assert "linkStyle 1 stroke:#d73a49,stroke-width:2px" in text


def test_format_mermaid_dashes_type_checking_imports() -> None:
    text = graph_export.format_mermaid(_graph(("a", "b"), kind="type_checking"))

    assert "m_a -.-> m_b" in text


def test_format_dot_is_valid_and_escapes_names() -> None:
    graph = _graph(("a", "b"), kind="type_checking")
    graph.add_node('odd"name')
    graph = graph_export.mark_violations(graph, [("a", "b")])

    text = graph_export.format_dot(graph)

    assert text.startswith("digraph archetype {")
    assert text.endswith("}")
    assert '"odd\\"name" [label="odd\\"name"];' in text
    assert '"a" -> "b" [style=dashed, color="#d73a49", penwidth=2];' in text


def _imports(page: str) -> list[dict[str, object]]:
    data = page.split('<script id="imports" type="application/json">')[1].split("</script>")[0]
    return json.loads(data)


def _rows(page: str) -> list[list[str]]:
    """The module names in each row of the map."""
    rows = page[page.index('<div id="map"') : page.index("</main>")].split('<div class="row">')[1:]
    return [re.findall(r'data-name="([^"]+)"', row) for row in rows]


def test_format_html_is_self_contained() -> None:
    graph = graph_export.mark_violations(
        _graph(("app.api", "app.db"), ("app.db", "app.api"), ("app.api", "<script>")),
        [("app.api", "app.db")],
    )

    page = graph_export.format_html(graph, title="Graph & co")

    assert page.startswith("<!DOCTYPE html>")
    assert "<title>Graph &amp; co</title>" in page
    assert 'data-name="app.api"' in page
    assert "1 import breaking rules" in page
    assert "&lt;script&gt;" in page
    # Nothing is loaded from the network.
    assert "http://" not in page
    assert "https://" not in page
    assert "<script src" not in page
    assert "<link" not in page


def test_format_html_embeds_every_import_safely() -> None:
    graph = _graph(("app.api", "app.db"), ("app.db", "</script><b>"))
    graph.edges["app.api", "app.db"].update(violation=True, count=3)
    graph.edges["app.db", "</script><b>"]["kind"] = "type_checking"

    page = graph_export.format_html(graph)

    assert page.count("</script>") == 2
    assert _imports(page) == [
        {
            "source": "app.api",
            "target": "app.db",
            "count": 3,
            "typing": False,
            "violation": True,
            "places": ["/app/api.py:1"],
        },
        {
            "source": "app.db",
            "target": "</script><b>",
            "count": 1,
            "typing": True,
            "violation": False,
            "places": ["/app/db.py:2"],
        },
    ]


def test_format_html_shortens_long_lists_of_places() -> None:
    graph = _graph(("app.a", "app.b"))
    graph.edges["app.a", "app.b"]["sites"] = [_site("a.py", line) for line in range(1, 14)]

    places = _imports(graph_export.format_html(graph))[0]["places"]

    assert places == [f"a.py:{line}" for line in range(1, 11)] + ["... and 3 more"]


def test_format_html_puts_modules_above_what_they_import() -> None:
    graph = _graph(("app.a", "app.b"), ("app.b", "app.c"), ("app.a", "app.c"), ("app.x", "app.c"))

    assert _rows(graph_export.format_html(graph)) == [["app.a", "app.x"], ["app.b"], ["app.c"]]


def test_format_html_keeps_cycles_in_their_place() -> None:
    # Everything but one import of the cycle still points down.
    graph = _graph(
        ("app.main", "app.a"), ("app.a", "app.b"), ("app.b", "app.c"), ("app.c", "app.a"), ("app.c", "app.util")
    )

    rows = _rows(graph_export.format_html(graph))
    row_of = {name: index for index, row in enumerate(rows) for name in row}

    assert rows[0] == ["app.main"]
    assert rows[-1] == ["app.util"]
    assert sum(row_of[source] >= row_of[target] for source, target in graph.edges) == 1


def test_format_html_groups_modules_by_package() -> None:
    graph = _graph(("app.api.views", "app.db.models"), ("app.api", "app.api.views"), ("app.db.models", "app.db.base"))

    page = graph_export.format_html(graph)

    assert re.findall(r"<h2>(.*?)</h2>", page) == ["app.api", "app.db"]
    assert _rows(page) == [["app.api", "app.api.views"], ["app.db.models", "app.db.base"]]
    assert ">__init__</button>" in page
    assert ">views</button>" in page


def test_format_html_limits_the_number_of_packages() -> None:
    graph = nx.DiGraph()
    for package in range(4):
        for child in range(6):
            graph.add_node(f"app.p{package}.c{child}.module")

    page = graph_export.format_html(graph)

    assert re.findall(r"<h2>(.*?)</h2>", page) == ["app.p0", "app.p1", "app.p2", "app.p3"]
    assert ">c0.module</button>" in page


def test_format_html_keeps_the_boxes_of_a_project_with_many_packages() -> None:
    graph = nx.DiGraph()
    graph.add_nodes_from(f"app.p{package:02}.module" for package in range(30))

    page = graph_export.format_html(graph)

    assert re.findall(r"<h2>(.*?)</h2>", page) == [f"app.p{package:02}" for package in range(30)]


def test_format_html_draws_all_arrows_only_when_they_are_few() -> None:
    crowded = _graph(*((f"app.a{a}", f"app.b{b}") for a in range(10) for b in range(10)))

    assert '<input id="all" type="checkbox" checked>' in graph_export.format_html(_graph(("a", "b")))
    assert '<input id="all" type="checkbox" >' in graph_export.format_html(crowded)


def test_format_html_has_a_diagram_and_a_map() -> None:
    page = graph_export.format_html(_graph(("app.api.views", "app.db.models")))

    assert '<div id="diagram" role="region" aria-label="Diagram" hidden></div>' in page
    assert '<button id="view-diagram" type="button" aria-pressed="false">Diagram</button>' in page
    assert '<button id="view-map" type="button" aria-pressed="true">All modules</button>' in page


def test_format_html_shows_how_many_modules_a_package_has() -> None:
    graph = _graph(*((f"app.api.m{index}", "app.db.base") for index in range(1000)))
    page = graph_export.format_html(graph)

    assert re.findall(r'<h2>(.*?)</h2><span class="size">(.*?)</span>', page) == [
        ("app.api", "1,000"),
        ("app.db", "1"),
    ]
    assert "1,001 modules, 1,000 imports" in page


def test_format_html_marks_focused_modules_and_module_counts() -> None:
    graph = _graph(("app.api.views", "app.db"), ("app.api.forms", "app.db"))
    graph = graph_export.collapse(graph_export.focus(graph, ["app.db"]), 2)

    page = graph_export.format_html(graph)

    assert 'class="module focused" data-name="app.db"' in page
    assert ">api (2 modules)</button>" in page


def _legend_items(page: str) -> list[str]:
    start = page.index('<ul class="legend"')
    legend = ElementTree.fromstring(page[start : page.index("</ul>", start) + 5])
    return ["".join(item.itertext()) for item in legend]


def test_format_html_legend_explains_what_the_graph_shows() -> None:
    graph = _graph(("app.a", "app.b"), ("app.b", "app.c"), ("app.a", "app.c"))
    assert _legend_items(graph_export.format_html(graph)) == ["points to the imported module"]

    graph.edges["app.a", "app.b"]["violation"] = True
    graph.edges["app.b", "app.c"]["kind"] = "type_checking"
    graph.edges["app.a", "app.c"]["count"] = 3
    assert _legend_items(graph_export.format_html(graph)) == [
        "points to the imported module",
        "breaks a rule",
        "type checking only",
        "2how many imports an arrow stands for",
    ]


def test_format_html_has_search_and_reset_controls() -> None:
    page = graph_export.format_html(_graph(("app.a", "app.b")))

    assert '<input id="search" type="search"' in page
    assert '<span id="found" role="status">' in page
    assert '<div id="results" hidden></div>' in page
    assert 'aria-label="Zoom in"' in page
    assert 'aria-label="Zoom out"' in page
    assert '<button id="reset" type="button">Reset view</button>' in page


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to parse the script")
def test_format_html_script_is_valid_javascript(tmp_path: Path) -> None:
    page = graph_export.format_html(_graph(("app.a", "app.b")))
    script = tmp_path / "graph.js"
    script.write_text(page.rsplit("<script>")[-1].split("</script>")[0], encoding="utf-8")

    result = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js to run the script")
def test_format_html_finds_what_a_change_can_affect(tmp_path: Path) -> None:
    graph = _graph(
        ("app.api", "app.services"),
        ("app.services", "app.db"),
        ("app.db", "app.api"),  # a cycle
        ("app.cli", "app.api"),
        ("app.cli", "app.services"),  # shorter than through app.api
        ("app.types", "app.db"),
        ("app.db", "app.log"),
    )
    graph.edges["app.types", "app.db"]["kind"] = "type_checking"
    page = graph_export.format_html(graph)
    functions = page.split("// --- Impact")[1].split("// --- Arrows")[0]
    script = tmp_path / "impact.js"
    script.write_text(
        f"const imports = {json.dumps(_imports(page))};\n//{functions}\n"
        "const affected = affectedBy('app.db');\n"
        "console.log(JSON.stringify([...affected].map(([name, { steps }]) =>"
        " [name, steps, wayFrom(name, affected).map(i => i.target)])));\n",
        encoding="utf-8",
    )

    result = subprocess.run(["node", str(script)], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    assert sorted(json.loads(result.stdout)) == [
        ["app.api", 2, ["app.services", "app.db"]],
        ["app.cli", 2, ["app.services", "app.db"]],
        ["app.services", 1, ["app.db"]],
    ]


def test_format_html_handles_an_empty_graph() -> None:
    page = graph_export.format_html(nx.DiGraph())

    assert "0 modules, 0 imports" in page
    assert "No modules to show." in page
    assert '<ul class="legend"' not in page
    assert "__LEGEND__" not in page


# --- CLI ---------------------------------------------------------------------


def test_graph_json_uses_project_relative_paths(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)

    result = CliRunner().invoke(cli, ["graph", str(project_path), "--format", "json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    files = {edge["file"] for edge in payload["edges"]}
    files |= {site["file"] for edge in payload["edges"] for site in edge["sites"]}
    assert files
    assert all(file.startswith("simple_project/") for file in files)
    assert str(tmp_path) not in result.output


def test_graph_focus_and_depth(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)
    runner = CliRunner()

    result = runner.invoke(
        cli,
        ["graph", str(project_path), "--format", "json", "--focus", "simple_project.main"],
    )
    deeper = runner.invoke(
        cli,
        [
            "graph",
            str(project_path),
            "--format",
            "json",
            "--focus",
            "simple_project.main",
            "--depth",
            "2",
        ],
    )

    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["nodes"] == ["simple_project.api", "simple_project.main"]
    assert "simple_project.db" in json.loads(deeper.output)["nodes"]


def test_graph_depth_without_focus_is_an_error(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)

    result = CliRunner().invoke(cli, ["graph", str(project_path), "--depth", "2"])

    assert result.exit_code == 2
    assert "--depth only works with --focus" in result.output


def test_graph_unmatched_focus_is_an_error(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)

    result = CliRunner().invoke(cli, ["graph", str(project_path), "--focus", "simple_project.nope"])

    assert result.exit_code == 1
    assert "matches no modules" in result.output


def test_graph_collapse_to(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)

    result = CliRunner().invoke(
        cli, ["graph", str(project_path), "--format", "dot", "--collapse-to", "2"]
    )

    assert result.exit_code == 0, result.output
    assert '"simple_project.internal" [label="simple_project.internal (2 modules)"];' in result.output
    assert '"simple_project.api" -> "simple_project.internal";' in result.output


def test_graph_highlight_violations(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)
    (project_path / "architecture.py").write_text(
        "\n".join(
            [
                "from archetype import imports, rule",
                "",
                '@rule("api-no-db")',
                "def api_no_db():",
                '    imports("simple_project.api").must_not_import("simple_project.db")',
                "",
            ]
        ),
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli, ["graph", str(project_path), "--format", "json", "--highlight-violations"]
    )

    assert result.exit_code == 0, result.output
    flagged = [
        (edge["source"], edge["target"])
        for edge in json.loads(result.output)["edges"]
        if edge["violation"]
    ]
    assert flagged == [("simple_project.api", "simple_project.db")]


def test_graph_highlight_violations_needs_architecture_py(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)

    result = CliRunner().invoke(cli, ["graph", str(project_path), "--highlight-violations"])

    assert result.exit_code == 1
    assert "--highlight-violations needs architecture.py" in result.output


def test_graph_html_format(tmp_path: Path) -> None:
    project_path = _fixture_project(tmp_path)

    result = CliRunner().invoke(cli, ["graph", str(project_path), "--format", "html"])

    assert result.exit_code == 0, result.output
    assert result.output.startswith("<!DOCTYPE html>")
    assert "Import graph: project" in result.output
    assert 'data-name="simple_project.api"' in result.output

from __future__ import annotations

import json
import shutil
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


def test_format_html_is_self_contained() -> None:
    graph = graph_export.mark_violations(
        _graph(("app.api", "app.db"), ("app.db", "app.api"), ("app.api", "<script>")),
        [("app.api", "app.db")],
    )

    page = graph_export.format_html(graph, title="Graph & co")

    assert page.startswith("<!DOCTYPE html>")
    assert "<title>Graph &amp; co</title>" in page
    assert 'data-name="app.api"' in page
    assert "class=\"edge runtime violation\"" in page
    assert "1 import breaking rules" in page
    assert "&lt;script&gt;" in page
    # Nothing is loaded from the network.
    assert "http://" not in page
    assert "https://" not in page
    assert "<script src" not in page
    assert "<link" not in page


@pytest.mark.parametrize(
    "edges",
    [
        [("app.a", "app.d"), ("app.b", "app.d")],
        [("app.a", "app.b"), ("app.a", "app.d")],
    ],
    ids=["incoming", "outgoing"],
)
def test_format_html_keeps_import_counts_separate(edges: list[tuple[str, str]]) -> None:
    graph = _graph(*edges)
    for count, edge in enumerate(edges, start=2):
        graph.edges[edge]["count"] = count

    page = graph_export.format_html(graph)
    svg = ElementTree.fromstring(page[page.index("<svg "):page.index("</svg>") + 6])
    labels = svg.findall('.//g[@class="edge-group"]/text[@class="count"]')

    assert [label.text for label in labels] == ["2", "3"]
    assert len({(label.attrib["x"], label.attrib["y"]) for label in labels}) == 2


def test_format_html_keeps_count_clear_of_intermediate_module() -> None:
    graph = _graph(("app.a", "app.b"), ("app.b", "app.c"), ("app.a", "app.c"))
    graph.edges["app.a", "app.c"]["count"] = 2

    page = graph_export.format_html(graph)
    svg = ElementTree.fromstring(page[page.index("<svg "):page.index("</svg>") + 6])
    labels = svg.findall('.//g[@class="edge-group"]/text[@class="count"]')
    assert len(labels) == 1
    label = labels[0]
    x, y = float(label.attrib["x"]), float(label.attrib["y"])
    boxes = svg.findall('.//g[@class="node"]/rect')
    for box in boxes:
        left = float(box.attrib["x"])
        top = float(box.attrib["y"])
        right = left + float(box.attrib["width"])
        bottom = top + float(box.attrib["height"])
        assert not (left < x + 3 and x - 3 < right and top < y and y - 10 < bottom)


def test_format_html_keeps_cycle_import_counts_in_viewbox() -> None:
    graph = _graph(("app.a", "app.b"), ("app.b", "app.a"))
    for edge in graph.edges:
        graph.edges[edge]["count"] = 2

    page = graph_export.format_html(graph)
    svg = ElementTree.fromstring(page[page.index("<svg "):page.index("</svg>") + 6])
    _, _, width, height = map(float, svg.attrib["viewBox"].split())
    labels = svg.findall('.//g[@class="edge-group"]/text[@class="count"]')

    assert len(labels) == 2
    for label in labels:
        assert 0 < float(label.attrib["x"]) < width
        assert 10 < float(label.attrib["y"]) < height


def test_format_html_handles_an_empty_graph() -> None:
    page = graph_export.format_html(nx.DiGraph())

    assert "0 modules, 0 imports" in page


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

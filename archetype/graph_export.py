"""Shape and render the import graph for ``archetype graph``.

The functions here take the graph from ``build_import_graph()`` and return
new graphs or text; they never change the graph they are given. A typical
export runs, in order: :func:`relative_paths`, :func:`focus`,
:func:`mark_violations`, :func:`collapse`, then one of the ``format_*``
functions.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import networkx as nx

from archetype.analysis.imports import _summarize_edge, edge_import_sites
from archetype.analysis.models import Violation
from archetype.analysis.pattern import find_matching_nodes, suggest_patterns

GRAPH_SCHEMA_VERSION = 1

# Separators the built-in rules put between modules when a violation's
# message is an import chain ("a → b → c", "a imports b imports a").
_CHAIN_SEPARATORS = (" → ", " imports ")
_VIOLATION_COLOR = "#d73a49"


class GraphExportError(ValueError):
    """Raised when export options do not fit the graph, such as an unmatched --focus."""


def _relative_file(file: object, root: Path) -> object:
    if not file:
        return file
    path = Path(str(file))
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return path.as_posix()


def relative_paths(graph: nx.DiGraph, root: Path) -> nx.DiGraph:
    """Return a copy of ``graph`` whose import file paths are relative to ``root``.

    Paths outside ``root`` keep their absolute form, written with forward
    slashes.
    """
    result = nx.DiGraph()
    result.add_nodes_from(graph.nodes(data=True))
    for source, target in graph.edges:
        sites = [
            {**site, "file": _relative_file(site.get("file"), root)}
            for site in edge_import_sites(graph, source, target)
        ]
        data = dict(graph.edges[source, target])
        data.update(_summarize_edge(sites))
        result.add_edge(source, target, **data)
    return result


def focus(graph: nx.DiGraph, patterns: Sequence[str], depth: int = 1) -> nx.DiGraph:
    """Return the part of ``graph`` within ``depth`` imports of the focused modules.

    A module is focused when it matches any of ``patterns`` (the same module
    patterns rules use). Imports are followed in both directions: what the
    focused modules import, and what imports them. Every edge between kept
    modules is kept.
    """
    nodes = sorted(str(node) for node in graph.nodes)
    seeds: set[str] = set()
    for pattern in patterns:
        try:
            matches = find_matching_nodes(pattern, nodes)
        except ValueError as exc:
            raise GraphExportError(str(exc)) from exc
        if not matches:
            message = f"--focus pattern '{pattern}' matches no modules."
            suggestions = suggest_patterns(pattern, nodes)
            if suggestions:
                message += " Did you mean: " + ", ".join(suggestions) + "?"
            raise GraphExportError(message)
        seeds.update(matches)

    kept = set(seeds)
    frontier = set(seeds)
    for _ in range(depth):
        reached: set[str] = set()
        for node in frontier:
            reached.update(graph.successors(node))
            reached.update(graph.predecessors(node))
        frontier = reached - kept
        if not frontier:
            break
        kept |= frontier

    result = graph.subgraph(kept).copy()
    for node in seeds:
        result.nodes[node]["focused"] = True
    return result


def _violation_chain(violation: Violation) -> list[str]:
    for separator in _CHAIN_SEPARATORS:
        if separator in violation.message:
            return [part.strip() for part in violation.message.split(separator)]
    return []


def violation_edges(graph: nx.DiGraph, violations: Iterable[Violation]) -> set[tuple[str, str]]:
    """Return the edges of ``graph`` that the given violations are about.

    A violation about one import marks that import. A violation whose
    message is an import chain (an indirect import or a cycle) marks every
    import along the chain. Imports that are not in ``graph`` are ignored.
    """
    edges: set[tuple[str, str]] = set()
    for violation in violations:
        chain = _violation_chain(violation)
        hops = list(pairwise(chain))
        found = [hop for hop in hops if graph.has_edge(*hop)]
        if found and len(found) == len(hops):
            edges.update(found)
            continue
        if violation.target and graph.has_edge(violation.module, violation.target):
            edges.add((violation.module, violation.target))
    return edges


def mark_violations(graph: nx.DiGraph, edges: Iterable[tuple[str, str]]) -> nx.DiGraph:
    """Return a copy of ``graph`` with ``violation=True`` on the given edges."""
    result = graph.copy()
    for source, target in edges:
        if result.has_edge(source, target):
            result.edges[source, target]["violation"] = True
    return result


def _collapsed_name(module: str, level: int) -> str:
    return ".".join(module.split(".")[:level])


def collapse(graph: nx.DiGraph, level: int) -> nx.DiGraph:
    """Return ``graph`` with modules merged into packages ``level`` names deep.

    With ``level=2``, ``myapp.api.views`` and ``myapp.api.forms`` both become
    ``myapp.api``. Each node gets a ``modules`` count; each edge gets a
    ``count`` of the module imports it stands for. Imports inside one merged
    package disappear.
    """
    if level < 1:
        raise GraphExportError("--collapse-to must be 1 or more.")
    result = nx.DiGraph()
    for node, data in graph.nodes(data=True):
        name = _collapsed_name(str(node), level)
        if name not in result:
            result.add_node(name, modules=0)
        result.nodes[name]["modules"] += int(data.get("modules", 1))
        if data.get("focused"):
            result.nodes[name]["focused"] = True

    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for source, target, data in graph.edges(data=True):
        key = (_collapsed_name(str(source), level), _collapsed_name(str(target), level))
        if key[0] == key[1]:
            continue
        entry = merged.setdefault(key, {"count": 0, "sites": [], "violation": False})
        entry["count"] += int(data.get("count", 1))
        entry["sites"].extend(edge_import_sites(graph, source, target))
        entry["violation"] = entry["violation"] or bool(data.get("violation"))

    for (source, target), entry in merged.items():
        attributes = _summarize_edge(entry["sites"])
        attributes["count"] = entry["count"]
        if entry["violation"]:
            attributes["violation"] = True
        result.add_edge(source, target, **attributes)
    return result


def _sorted_edges(graph: nx.DiGraph) -> list[tuple[str, str, Mapping[str, Any]]]:
    return sorted(graph.edges(data=True), key=lambda edge: (str(edge[0]), str(edge[1])))


def format_json(graph: nx.DiGraph, *, with_violations: bool = False) -> dict[str, object]:
    """Return the JSON export: ``nodes`` and ``edges`` with their import sites."""
    edges = []
    for source, target, data in _sorted_edges(graph):
        edge: dict[str, object] = {
            "source": source,
            "target": target,
            "file": data.get("file"),
            "line": int(data.get("line") or 0),
            "kind": data.get("kind", "runtime"),
            "count": int(data.get("count", 1)),
            "sites": [
                {
                    "file": site.get("file"),
                    "line": int(site.get("line") or 0),
                    "kind": site.get("kind", "runtime"),
                }
                for site in edge_import_sites(graph, source, target)
            ],
        }
        if with_violations:
            edge["violation"] = bool(data.get("violation"))
        edges.append(edge)
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "nodes": sorted(str(node) for node in graph.nodes),
        "edges": edges,
    }


def _mermaid_node_id(module_name: str) -> str:
    return "m_" + re.sub(r"[^0-9A-Za-z_]", "_", module_name)


def _node_label(name: str, data: Mapping[str, Any]) -> str:
    modules = data.get("modules")
    if modules and modules > 1:
        return f"{name} ({modules} modules)"
    return name


def format_mermaid(graph: nx.DiGraph) -> str:
    """Return a Mermaid flowchart. Type-checking-only imports are dashed."""
    lines = ["graph LR"]
    for node in sorted(str(node) for node in graph.nodes):
        label = _node_label(node, graph.nodes[node]).replace('"', "#quot;")
        lines.append(f'  {_mermaid_node_id(node)}["{label}"]')
    violation_links: list[int] = []
    for index, (source, target, data) in enumerate(_sorted_edges(graph)):
        arrow = "-.->" if data.get("kind") == "type_checking" else "-->"
        count = int(data.get("count", 1))
        label = f"|{count}|" if count > 1 else ""
        lines.append(
            f"  {_mermaid_node_id(source)} {arrow}{label} {_mermaid_node_id(target)}"
        )
        if data.get("violation"):
            violation_links.append(index)
    if violation_links:
        indexes = ",".join(str(index) for index in violation_links)
        lines.append(f"  linkStyle {indexes} stroke:{_VIOLATION_COLOR},stroke-width:2px")
    focused = sorted(str(node) for node, data in graph.nodes(data=True) if data.get("focused"))
    if focused:
        lines.append("  classDef focused stroke-width:3px")
        lines.append(
            "  class " + ",".join(_mermaid_node_id(node) for node in focused) + " focused"
        )
    return "\n".join(lines)


def _dot_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def format_dot(graph: nx.DiGraph) -> str:
    """Return a Graphviz DOT graph. Type-checking-only imports are dashed."""
    lines = [
        "digraph archetype {",
        "  rankdir=LR;",
        '  node [shape=box, style=rounded, fontname="Helvetica"];',
        '  edge [fontname="Helvetica", fontsize=10];',
    ]
    for node in sorted(str(node) for node in graph.nodes):
        data = graph.nodes[node]
        attributes = [f"label={_dot_quote(_node_label(node, data))}"]
        if data.get("focused"):
            attributes.append("penwidth=2.5")
        lines.append(f"  {_dot_quote(node)} [{', '.join(attributes)}];")
    for source, target, data in _sorted_edges(graph):
        attributes = []
        count = int(data.get("count", 1))
        if count > 1:
            attributes.append(f'label="{count}"')
        if data.get("kind") == "type_checking":
            attributes.append("style=dashed")
        if data.get("violation"):
            attributes.append(f'color="{_VIOLATION_COLOR}", penwidth=2')
        suffix = f" [{', '.join(attributes)}]" if attributes else ""
        lines.append(f"  {_dot_quote(source)} -> {_dot_quote(target)}{suffix};")
    lines.append("}")
    return "\n".join(lines)


# --- Self-contained HTML ----------------------------------------------------

_CHAR_WIDTH = 7.2
_NODE_HEIGHT = 26
_ROW_GAP = 14
_COLUMN_GAP = 90
_MARGIN = 24
_Point = tuple[float, float]
_Box = tuple[float, float, float, float]


def _acyclic_edges(graph: nx.DiGraph) -> list[tuple[str, str]]:
    """The edges of ``graph`` minus those that close a cycle in a depth-first walk."""
    state: dict[str, int] = {}  # 1 while on the walk's path, 2 when finished
    kept: list[tuple[str, str]] = []
    for root in sorted(str(node) for node in graph.nodes):
        if root in state:
            continue
        state[root] = 1
        stack = [(root, iter(sorted(str(n) for n in graph.successors(root))))]
        while stack:
            node, successors = stack[-1]
            successor = next(successors, None)
            if successor is None:
                state[node] = 2
                stack.pop()
            elif state.get(successor) == 1:
                continue  # a back edge: it closes a cycle
            else:
                kept.append((node, successor))
                if successor not in state:
                    state[successor] = 1
                    stack.append(
                        (successor, iter(sorted(str(n) for n in graph.successors(successor))))
                    )
    return kept


def _layers(graph: nx.DiGraph) -> dict[str, int]:
    """Column of each node: importers on the left, imported modules to the right.

    In a cycle, the import that closes it points back to the left.
    """
    dag = nx.DiGraph()
    dag.add_nodes_from(str(node) for node in graph.nodes)
    dag.add_edges_from(_acyclic_edges(graph))
    column: dict[str, int] = {}
    for node in nx.topological_sort(dag):
        column[node] = max((column[p] + 1 for p in dag.predecessors(node)), default=0)
    return column


def _layout(graph: nx.DiGraph) -> tuple[dict[str, tuple[float, float, float]], float, float]:
    """Return ``{node: (x, y, width)}`` and the drawing's width and height."""
    layer_of = _layers(graph)
    columns: dict[int, list[str]] = {}
    for node in sorted(layer_of):
        columns.setdefault(layer_of[node], []).append(node)

    # A few barycenter sweeps put each module near the modules it imports
    # and is imported by, which removes most crossings.
    neighbours = {
        node: [str(n) for n in (*graph.predecessors(node), *graph.successors(node))]
        for node in layer_of
    }
    for _ in range(4):
        position = {
            node: index for nodes in columns.values() for index, node in enumerate(nodes)
        }
        for index in sorted(columns):
            weights = {}
            for node in columns[index]:
                linked = [position[n] for n in neighbours[node] if layer_of[n] != index]
                weights[node] = sum(linked) / len(linked) if linked else position[node]
            columns[index].sort(key=lambda node: (weights[node], node))

    placed: dict[str, tuple[float, float, float]] = {}
    x = float(_MARGIN)
    height = 0.0
    for index in sorted(columns):
        labels = {
            node: _node_label(node, graph.nodes[node]) for node in columns[index]
        }
        width = max(len(label) for label in labels.values()) * _CHAR_WIDTH + 20
        for row, node in enumerate(columns[index]):
            y = _MARGIN + row * (_NODE_HEIGHT + _ROW_GAP)
            placed[node] = (x, y, width)
            height = max(height, y + _NODE_HEIGHT)
        x += width + _COLUMN_GAP
    return placed, max(x - _COLUMN_GAP + _MARGIN, 200.0), height + _MARGIN


def _edge_path(
    source: tuple[float, float, float], target: tuple[float, float, float]
) -> tuple[str, tuple[_Point, ...]]:
    """Return the cubic path and its control points."""
    sx, sy, sw = source
    tx, ty, tw = target
    sy += _NODE_HEIGHT / 2
    ty += _NODE_HEIGHT / 2
    if tx > sx:
        start_x, end_x = sx + sw, tx
        bend = max((end_x - start_x) / 2, 30)
        start, end = (start_x, sy), (end_x, ty)
        control1, control2 = (start_x + bend, sy), (end_x - bend, ty)
    elif tx < sx:
        # An import that closes a cycle points back: run it under both modules.
        start_x, end_x = sx + sw / 2, tx + tw / 2
        start_y, end_y = sy + _NODE_HEIGHT / 2, ty + _NODE_HEIGHT / 2
        drop = max(start_y, end_y) + 30 + (start_x - end_x) * 0.08
        start, end = (start_x, start_y), (end_x, end_y)
        control1, control2 = (start_x, drop), (end_x, drop)
    else:
        # Same column: loop out to the right.
        start_x, end_x = sx + sw, tx + tw
        reach = max(start_x, end_x) + 40 + abs(ty - sy) / 4
        start, end = (start_x, sy), (end_x, ty)
        control1, control2 = (reach, sy), (reach, ty)

    path = (
        f"M{start[0]:.1f},{start[1]:.1f} C{control1[0]:.1f},{control1[1]:.1f} "
        f"{control2[0]:.1f},{control2[1]:.1f} {end[0]:.1f},{end[1]:.1f}"
    )
    return path, (start, control1, control2, end)


def _count_position(
    points: tuple[_Point, ...], count: int, occupied: list[_Box]
) -> _Point:
    """Place a label along its edge, preferring the middle and clear space."""
    # Estimate a padded box for the 10px count text. A long edge may cross
    # a module in another column, or its midpoint may meet another label.
    half_width = 3.5 * len(str(count)) + 2
    fallback = (0.0, 0.0)
    for t in (0.5, 0.35, 0.65, 0.2, 0.8, 0.1, 0.9):
        u = 1 - t
        weights = (u**3, 3 * u**2 * t, 3 * u * t**2, t**3)
        x = sum(w * point[0] for w, point in zip(weights, points, strict=True))
        y = sum(w * point[1] for w, point in zip(weights, points, strict=True)) - 4
        box = (x - half_width, y - 12, x + half_width, y + 2)
        if t == 0.5:
            fallback = (x, y)
        if not any(
            left < box[2] and box[0] < right and top < box[3] and box[1] < bottom
            for left, top, right, bottom in occupied
        ):
            occupied.append(box)
            return x, y
    # Very dense graphs can have no clear sampled point. Keep a visible
    # count on the edge rather than dropping it.
    x, y = fallback
    occupied.append((x - half_width, y - 12, x + half_width, y + 2))
    return x, y


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { color-scheme: light dark; --fg: #1f2328; --muted: #656d76; --bg: #ffffff;
    --node: #f6f8fa; --line: #8c959f; --accent: #0969da; --bad: __BAD__; }
  @media (prefers-color-scheme: dark) {
    :root { --fg: #e6edf3; --muted: #8d96a0; --bg: #0d1117; --node: #161b22;
      --line: #6e7681; --accent: #4493f8; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; font: 13px/1.4 system-ui, sans-serif; color: var(--fg);
    background: var(--bg); display: flex; flex-direction: column; height: 100vh; }
  header { display: flex; gap: 16px; align-items: center; padding: 10px 16px;
    border-bottom: 1px solid var(--line); flex-wrap: wrap; }
  header h1 { font-size: 15px; margin: 0; }
  header .stats, header .hint { color: var(--muted); }
  header input { font: inherit; padding: 4px 8px; min-width: 220px; color: var(--fg);
    background: var(--node); border: 1px solid var(--line); border-radius: 6px; }
  #canvas { flex: 1; overflow: hidden; cursor: grab; }
  #canvas.dragging { cursor: grabbing; }
  svg { width: 100%; height: 100%; display: block; }
  .node rect { fill: var(--node); stroke: var(--line); rx: 5; }
  .node.focused rect { stroke: var(--accent); stroke-width: 2.5; }
  .node text { fill: var(--fg); font: 12px ui-monospace, monospace; dominant-baseline: middle; }
  .node { cursor: pointer; }
  .edge { fill: none; stroke: var(--line); stroke-width: 1.2; }
  .edge.type_checking { stroke-dasharray: 5 4; }
  .edge.violation { stroke: var(--bad); stroke-width: 2.2; }
  .count { fill: var(--muted); font-size: 10px; }
  .faded { opacity: 0.12; }
  .match rect { stroke: var(--accent); stroke-width: 2.5; }
  .active rect { fill: var(--accent); }
  .active text { fill: var(--bg); }
</style>
</head>
<body>
<header>
  <h1>__TITLE__</h1>
  <span class="stats">__STATS__</span>
  <input id="search" type="search" placeholder="Find a module" aria-label="Find a module">
  <span class="hint">Click a module to show its imports. Drag to pan, scroll to zoom.</span>
</header>
<div id="canvas">
<svg id="graph" viewBox="0 0 __WIDTH__ __HEIGHT__" role="img" aria-label="Import graph">
<defs>
  <marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--line)"/></marker>
  <marker id="arrow-bad" viewBox="0 0 10 10" refX="10" refY="5" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--bad)"/></marker>
</defs>
<g id="viewport">
__EDGES__
__NODES__
</g>
</svg>
</div>
<script>
(function () {
  const svg = document.getElementById("graph");
  const canvas = document.getElementById("canvas");
  const nodes = Array.from(svg.querySelectorAll(".node"));
  const edges = Array.from(svg.querySelectorAll(".edge-group"));
  let box = svg.viewBox.baseVal;
  let selected = null;

  function clearState() {
    nodes.forEach(n => n.classList.remove("faded", "active"));
    edges.forEach(e => e.classList.remove("faded"));
  }
  function select(name) {
    clearState();
    if (!name || name === selected) { selected = null; return; }
    selected = name;
    const linked = new Set([name]);
    edges.forEach(e => {
      const hit = e.dataset.source === name || e.dataset.target === name;
      if (hit) { linked.add(e.dataset.source); linked.add(e.dataset.target); }
      else e.classList.add("faded");
    });
    nodes.forEach(n => {
      if (n.dataset.name === name) n.classList.add("active");
      else if (!linked.has(n.dataset.name)) n.classList.add("faded");
    });
  }
  nodes.forEach(n => n.addEventListener("click", ev => { ev.stopPropagation(); select(n.dataset.name); }));

  document.getElementById("search").addEventListener("input", ev => {
    const query = ev.target.value.trim().toLowerCase();
    nodes.forEach(n => n.classList.toggle("match", !!query && n.dataset.name.toLowerCase().includes(query)));
  });

  let drag = null;
  canvas.addEventListener("pointerdown", ev => {
    drag = { x: ev.clientX, y: ev.clientY, bx: box.x, by: box.y, moved: false };
    canvas.classList.add("dragging");
  });
  window.addEventListener("pointermove", ev => {
    if (!drag) return;
    const scale = box.width / svg.clientWidth;
    const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    box.x = drag.bx - dx * scale;
    box.y = drag.by - dy * scale;
  });
  window.addEventListener("pointerup", () => {
    if (drag && !drag.moved && selected) select(null);
    drag = null;
    canvas.classList.remove("dragging");
  });
  canvas.addEventListener("wheel", ev => {
    ev.preventDefault();
    const factor = ev.deltaY > 0 ? 1.15 : 1 / 1.15;
    const rect = svg.getBoundingClientRect();
    const px = box.x + (ev.clientX - rect.left) / rect.width * box.width;
    const py = box.y + (ev.clientY - rect.top) / rect.height * box.height;
    box.x = px - (px - box.x) * factor;
    box.y = py - (py - box.y) * factor;
    box.width *= factor;
    box.height *= factor;
  }, { passive: false });
})();
</script>
</body>
</html>
"""


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def format_html(graph: nx.DiGraph, *, title: str = "Import graph") -> str:
    """Return a single HTML page that draws the graph. It loads nothing from the network."""
    placed, width, height = _layout(graph) if graph.number_of_nodes() else ({}, 200.0, 80.0)

    edge_parts: list[str] = []
    occupied = [(x, y, x + w, y + _NODE_HEIGHT) for x, y, w in placed.values()]
    violations = 0
    for source, target, data in _sorted_edges(graph):
        classes = ["edge", str(data.get("kind", "runtime"))]
        marker = "arrow"
        if data.get("violation"):
            classes.append("violation")
            marker = "arrow-bad"
            violations += 1
        count = int(data.get("count", 1))
        sites = edge_import_sites(graph, source, target)
        tooltip_lines = [f"{source} imports {target}"]
        if count > 1:
            tooltip_lines[0] += f" ({_plural(count, 'import')})"
        tooltip_lines += [
            f"{site.get('file')}:{int(site.get('line') or 0)}" for site in sites[:10]
        ]
        if len(sites) > 10:
            tooltip_lines.append(f"... and {len(sites) - 10} more")
        path, points = _edge_path(placed[source], placed[target])
        label = ""
        if count > 1:
            label_x, label_y = _count_position(points, count, occupied)
            # Loops and back edges can extend beyond the node layout.
            width = max(width, label_x + _MARGIN)
            height = max(height, label_y + _MARGIN)
            label = (
                f'<text class="count" x="{label_x:.1f}" y="{label_y:.1f}" '
                f'text-anchor="middle">{count}</text>'
            )
        edge_parts.append(
            f'<g class="edge-group" data-source="{html.escape(source)}" '
            f'data-target="{html.escape(target)}">'
            f"<title>{html.escape(chr(10).join(tooltip_lines))}</title>"
            f'<path class="{" ".join(classes)}" d="{path}" marker-end="url(#{marker})"/>'
            f"{label}</g>"
        )

    node_parts: list[str] = []
    for node in sorted(placed):
        x, y, node_width = placed[node]
        data = graph.nodes[node]
        classes = "node focused" if data.get("focused") else "node"
        label = html.escape(_node_label(node, data))
        node_parts.append(
            f'<g class="{classes}" data-name="{html.escape(node)}">'
            f"<title>{html.escape(node)}</title>"
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{node_width:.1f}" height="{_NODE_HEIGHT}"/>'
            f'<text x="{x + 10:.1f}" y="{y + _NODE_HEIGHT / 2:.1f}">{label}</text></g>'
        )

    stats = (
        f"{_plural(graph.number_of_nodes(), 'module')}, "
        f"{_plural(graph.number_of_edges(), 'import')}"
    )
    if violations:
        stats += f", {_plural(violations, 'import')} breaking rules"
    replacements = {
        "__TITLE__": html.escape(title),
        "__STATS__": html.escape(stats),
        "__BAD__": _VIOLATION_COLOR,
        "__WIDTH__": f"{width:.0f}",
        "__HEIGHT__": f"{height:.0f}",
        "__EDGES__": "\n".join(edge_parts),
        "__NODES__": "\n".join(node_parts),
    }
    return re.sub(
        "|".join(re.escape(key) for key in replacements),
        lambda match: replacements[match.group(0)],
        _HTML_TEMPLATE,
    )


def dumps_json(graph: nx.DiGraph, *, with_violations: bool = False) -> str:
    """Return :func:`format_json` as indented JSON text."""
    return json.dumps(
        format_json(graph, with_violations=with_violations), ensure_ascii=False, indent=2
    )

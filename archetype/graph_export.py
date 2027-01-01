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

# From this many arrows on, only those that break a rule are drawn at first.
_CROWDED_EDGES = 100
# Packages are split into subpackages as long as there are at most this many,
# or when they would all end up in a single box otherwise.
_MAX_PACKAGES = 16


def _ordered_component(graph: nx.DiGraph, members: Iterable[str]) -> list[str]:
    """Order modules that import each other so that few imports point backwards.

    This is the greedy heuristic of Eades, Lin and Smyth: take away modules
    nothing imports (first) and modules that import nothing (last), and when
    there are none, the module that imports the most and is imported the least.
    """
    left = sorted(members)
    inside = set(left)
    outgoing = {
        node: {t: int(graph.edges[node, t].get("count", 1)) for t in graph.successors(node) if t in inside and t != node}
        for node in left
    }
    incoming: dict[str, dict[str, int]] = {node: {} for node in left}
    for source, targets in outgoing.items():
        for target, count in targets.items():
            incoming[target][source] = count

    # How much more each module imports than it is imported.
    balance = {node: sum(outgoing[node].values()) - sum(incoming[node].values()) for node in left}
    first: list[str] = []
    last: list[str] = []
    while left:
        node = next((n for n in left if not incoming[n]), None)
        ends = first
        if node is None:
            node = next((n for n in left if not outgoing[n]), None)
            ends = last
        if node is None:
            node = max(left, key=balance.__getitem__)
            ends = first
        ends.append(node)
        left.remove(node)
        for target in outgoing.pop(node):
            balance[target] += incoming[target].pop(node)
        for source in incoming.pop(node):
            balance[source] -= outgoing[source].pop(node)
    return first + last[::-1]


def _levels(graph: nx.DiGraph) -> list[list[str]]:
    """Sort the nodes into rows: each imports from the rows below it.

    Only imports that are part of a cycle can point up or stay in a row.
    """
    components = nx.condensation(graph)
    members = nx.get_node_attributes(components, "members")
    position: dict[str, int] = {}
    level: dict[str, int] = {}
    for component in nx.lexicographical_topological_sort(components, key=lambda c: min(members[c])):
        for node in _ordered_component(graph, members[component]):
            position[node] = len(position)
            above = [level[p] for p in graph.predecessors(node) if p in level and p != node]
            level[node] = max(above, default=-1) + 1
    rows: list[list[str]] = [[] for _ in range(max(level.values(), default=-1) + 1)]
    for node in sorted(level):
        rows[level[node]].append(node)
    return rows


def _packages(names: Iterable[str]) -> dict[str, str]:
    """The package box each module goes in: its package, or a parent of it.

    Uses the deepest packages that still make a map of a few boxes.
    """
    known = sorted(names)
    parents = {name.rpartition(".")[0] for name in known}
    # A package's own module, its __init__.py, goes with the package's modules.
    package = {name: name if name in parents else name.rpartition(".")[0] for name in known}
    depth = max((key.count(".") + 1 for key in package.values()), default=1)
    while depth > 1:
        boxes = {_collapsed_name(key, depth) for key in package.values()}
        if len(boxes) <= _MAX_PACKAGES or len({_collapsed_name(key, depth - 1) for key in boxes}) == 1:
            break
        depth -= 1
    return {name: _collapsed_name(key, depth) for name, key in package.items()}


def _package_graph(graph: nx.DiGraph, package: Mapping[str, str]) -> nx.DiGraph:
    result = nx.DiGraph()
    result.add_nodes_from(sorted(set(package.values())))
    for source, target, data in _sorted_edges(graph):
        ends = package[str(source)], package[str(target)]
        if ends[0] != ends[1]:
            count = result.edges[ends]["count"] if result.has_edge(*ends) else 0
            result.add_edge(*ends, count=count + int(data.get("count", 1)))
    return result


def _module_buttons(graph: nx.DiGraph, nodes: Iterable[str], package: str) -> str:
    buttons = []
    for node in nodes:
        data = graph.nodes[node]
        short = node[len(package) + 1 :] if package and node != package else node
        if package and node == package:
            short = "__init__"
        classes = "module focused" if data.get("focused") else "module"
        buttons.append(
            f'<button type="button" class="{classes}" data-name="{html.escape(node)}" '
            f'title="{html.escape(node)}">{html.escape(_node_label(short, data))}</button>'
        )
    return "\n".join(buttons)


def _map_html(graph: nx.DiGraph) -> str:
    """The rows of package boxes, or of modules when there is a single package."""
    if not graph.number_of_nodes():
        return '<p class="empty">No modules to show. Check the folder you ran archetype graph on.</p>'
    package = _packages(str(node) for node in graph.nodes)
    module_rows = _levels(graph)
    if len(set(package.values())) == 1:
        name = next(iter(package.values()))
        return "\n".join(
            f'<div class="row">\n{_module_buttons(graph, row, name)}\n</div>' for row in module_rows
        )
    rows = []
    for row in _levels(_package_graph(graph, package)):
        boxes = []
        for name in row:
            modules = [node for level in module_rows for node in level if package[node] == name]
            boxes.append(
                f'<section class="package">\n<header><h2>{html.escape(name or "Top level")}</h2>'
                f'<span class="size">{len(modules):,}</span></header>\n'
                f"<div>\n{_module_buttons(graph, modules, name)}\n</div>\n</section>"
            )
        rows.append('<div class="row">\n' + "\n".join(boxes) + "\n</div>")
    return "\n".join(rows)


def _import_data(graph: nx.DiGraph) -> str:
    """The imports as JSON for the page's script, safe inside a ``<script>``."""
    imports = []
    for source, target, data in _sorted_edges(graph):
        sites = edge_import_sites(graph, source, target)
        places = [f"{site['file']}:{int(site.get('line') or 0)}" for site in sites if site.get("file")]
        if len(places) > 10:
            places[10:] = [f"... and {len(places) - 10} more"]
        imports.append(
            {
                "source": source,
                "target": target,
                "count": int(data.get("count", 1)),
                "typing": data.get("kind") == "type_checking",
                "violation": bool(data.get("violation")),
                "places": places,
            }
        )
    return json.dumps(imports, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def _legend(graph: nx.DiGraph) -> str:
    """Explain the kinds of arrows and the numbers that ``graph`` shows."""
    edges = [data for _, _, data in graph.edges(data=True)]
    if not edges:
        return ""

    def arrow(classes: str, marker: str = "arrow") -> str:
        return (
            f'<svg viewBox="0 0 34 10" aria-hidden="true"><path class="arrow {classes}" '
            f'd="M0,5 L33,5" marker-end="url(#{marker})"/></svg>'
        )

    items = [arrow("") + "points to the imported module"]
    if any(data.get("violation") for data in edges):
        items.append(arrow("violation", "arrow-bad") + "breaks a rule")
    if any(data.get("kind") == "type_checking" for data in edges):
        items.append(arrow("typing") + "type checking only")
    if any(int(data.get("count", 1)) > 1 for data in edges):
        items.append("<b>2</b>how many imports an arrow stands for")
    rows = "\n".join(f"  <li>{item}</li>" for item in items)
    return f'<ul class="legend" aria-label="Legend">\n{rows}\n</ul>'


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  /* Colors the map is drawn with are read from here by the script. --out is what
     a module imports, --in what imports it, --near-* continues --in for modules
     further away. Each --on-* is the text on top. They are told apart from each
     other and from --bad with color blindness too. */
  :root { color-scheme: light;
    --ink: #0b0d12; --muted: #545c69; --ground: #ffffff; --card: #ffffff; --soft: #eef1f6; --line: #d5dae3; --control: #828a97;
    --accent: #1f5af0; --on-accent: #ffffff; --edge: #5d6675; --dim: #e9ecf2; --on-dim: #5d6572;
    --bad: __BAD__; --bad-text: #b42336; --out: #1f5af0; --on-out: #ffffff; --in: #955f00; --on-in: #ffffff;
    --near-2: #dd9b2b; --on-near-2: #0b0d12; --near-3: #f4cf86; --on-near-3: #0b0d12;
    --ui: system-ui, sans-serif; --mono: ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace; }
  :root[data-theme=dark] { color-scheme: dark;
    --ink: #f1f4f9; --muted: #a2abba; --ground: #0b0d12; --card: #161a22; --soft: #232935; --line: #2e3542; --control: #717b8d;
    --accent: #7d9fff; --on-accent: #0b0d12; --edge: #9aa4b5; --dim: #1a1f29; --on-dim: #8a94a5;
    --bad-text: #ff7b84; --out: #7d9fff; --on-out: #0b0d12; --in: #ffb938; --on-in: #0b0d12;
    --near-2: #cf8b22; --on-near-2: #0b0d12; --near-3: #835a15; --on-near-3: #ffffff; }
  * { box-sizing: border-box; }
  [hidden] { display: none !important; }
  ::selection { background: var(--accent); color: var(--on-accent); }
  html, body { height: 100%; overflow: clip; }
  body { margin: 0; font: 0.875rem/1.45 var(--ui); color: var(--ink); background: var(--ground); }
  h1, h2, h3, p, ul { margin: 0; padding: 0; }
  ul { list-style: none; }
  button { font: inherit; color: inherit; cursor: pointer; background: none; border: 1px solid transparent; border-radius: 8px; }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
  .icon { flex: none; width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; }
  .spoken, #map { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }

  #stage { position: fixed; inset: 0; width: 100%; height: 100%; touch-action: none; cursor: grab; }
  #stage.over { cursor: pointer; }
  #stage.moving { cursor: grabbing; }
  #map { position: fixed; top: 0; left: 0; }
  #map:has(.empty) { width: auto; height: auto; clip-path: none; white-space: normal; }

  .card { position: fixed; z-index: 2; background: var(--card); border: 1px solid var(--line); border-radius: 10px; }
  .bar { top: 12px; left: 12px; display: flex; align-items: center; gap: 12px; max-width: calc(100% - 24px); min-height: 52px; padding: 6px 8px 6px 14px; }
  .mark { flex: none; width: 28px; height: 22px; fill: currentColor; }
  .name { flex: none; max-width: 420px; margin-inline-end: 8px; }
  h1 { font-size: 0.9375rem; line-height: 1.25; letter-spacing: -0.01em; overflow-wrap: anywhere; }
  .name p { color: var(--muted); font-size: 0.75rem; font-variant-numeric: tabular-nums; }
  .name strong { color: var(--bad-text); font-weight: 600; }
  .search { position: relative; display: flex; align-items: center; flex: 0 1 300px; min-width: 200px; height: 38px; padding: 0 10px; background: var(--soft); border: 1px solid transparent; border-radius: 9px; }
  .search:focus-within { border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); }
  .search .icon { color: var(--muted); }
  .search input { flex: 1; min-width: 0; height: 100%; padding: 0 8px; font: inherit; color: inherit; background: none; border: 0; outline: none; }
  .search input::placeholder { color: var(--muted); opacity: 1; }
  .search input::-webkit-search-cancel-button { display: none; }
  #found { color: var(--muted); font-size: 0.75rem; white-space: nowrap; font-variant-numeric: tabular-nums; }
  #results { position: absolute; top: calc(100% + 12px); left: 0; width: max(100%, 340px); max-width: calc(100vw - 24px); max-height: min(440px, 60vh); overflow: auto; overscroll-behavior: contain;
    padding: 6px; background: var(--card); border: 1px solid var(--line); border-radius: 10px; }
  #results p { padding: 6px 10px; color: var(--muted); font-size: 0.75rem; }
  #results [role=option] { display: flex; gap: 12px; align-items: baseline; justify-content: space-between; padding: 7px 10px; border-radius: 8px; cursor: pointer; }
  #results [role=option] span { min-width: 0; font: 0.78rem/1.45 var(--mono); overflow-wrap: anywhere; }
  #results [role=option] small { flex: none; color: var(--muted); font-size: 0.75rem; font-variant-numeric: tabular-nums; }
  #results [aria-selected=true] { color: var(--on-accent); background: var(--accent); }
  #results [aria-selected=true] small { color: inherit; }

  .dock { left: 12px; bottom: 12px; display: flex; flex-wrap: wrap; gap: 4px 16px; align-items: center; max-width: calc(100% - 24px); padding: 6px 16px 6px 6px; }
  .open .dock { max-width: calc(100% - 388px); }
  .tools { display: flex; align-items: center; gap: 2px; }
  .tools button { display: grid; place-items: center; min-width: 36px; height: 36px; padding: 0 10px; }
  .tools button:has(.icon) { padding: 0; }
  .tools label { display: flex; gap: 8px; align-items: center; min-height: 36px; padding: 0 10px; cursor: pointer; }
  .tools input { width: 16px; height: 16px; margin: 0; accent-color: var(--accent); }
  .keys { display: flex; flex-wrap: wrap; gap: 2px 16px; color: var(--muted); font-size: 0.78rem; }
  /* All in one place, so that the map keeps its size when they take turns. */
  .states { display: grid; }
  .states p { grid-area: 1 / 1; visibility: hidden; }
  [data-mode=rest] .for-rest, [data-mode=focus] .for-focus, [data-mode=impact] .for-impact, [data-mode=match] .for-match { visibility: visible; }
  .legend { display: flex; flex-wrap: wrap; gap: 2px 16px; }
  .legend li { display: flex; gap: 7px; align-items: center; }
  .legend svg { width: 28px; height: 10px; }
  .arrow { fill: none; stroke: var(--edge); stroke-width: 1.5; }
  .arrow.typing { stroke-dasharray: 5 4; }
  .arrow.violation { stroke: var(--bad); stroke-width: 2.5; }
  .key { display: inline-block; width: 12px; height: 12px; margin-inline: 2px 6px; border-radius: 3px; vertical-align: -1px; }
  .key.out { background: var(--out); }
  .key.in, .key.near-1, .share .near-1 { background: var(--in); }
  .key.near-2, .share .near-2 { background: var(--near-2); }
  .key.near-3, .share .near-3 { background: var(--near-3); }
  .key.match { background: var(--accent); }

  .views { display: flex; gap: 2px; padding: 2px; background: var(--soft); border-radius: 8px; }
  .views button { min-height: 32px; padding: 0 12px; color: var(--muted); border-radius: 6px; }
  .views [aria-pressed=true] { color: var(--ink); background: var(--card); border-color: var(--control); font-weight: 600; }
  [data-view=diagram] .for-map, [data-view=diagram] #reset, [data-view=map] #note { display: none; }
  #note { display: flex; flex-wrap: wrap; gap: 2px 18px; color: var(--muted); font-size: 0.78rem; }
  .sample { display: inline-flex; gap: 7px; align-items: center; }
  .sample svg { width: 28px; height: 10px; }

  /* The diagram: boxes are neutral, and only what matters has a color. */
  #diagram { position: fixed; overflow: auto; overscroll-behavior: contain; display: flex; flex-direction: column; }
  .crumbs { flex: none; display: flex; flex-wrap: wrap; align-items: center; min-height: 36px; font-weight: 600; }
  .crumbs button { min-height: 32px; padding: 0 8px; color: var(--muted); font-weight: 400; }
  .crumbs button::after { content: "/"; margin-inline-start: 12px; color: var(--control); }
  .crumbs span { padding: 0 8px; overflow-wrap: anywhere; outline: none; }
  .area { flex: 1 0 auto; display: grid; place-items: center; padding: 8px 12px; }
  .plane { position: relative; }
  .lines { position: absolute; inset: 0; pointer-events: none; }
  .lines svg { display: block; overflow: visible; }
  #diagram .halo { fill: none; stroke: var(--ground); stroke-width: 7; }
  #diagram .line, .sample .line { fill: none; stroke: var(--tone); stroke-width: 1.5; }
  #diagram polygon, .sample polygon { fill: var(--tone); }
  .plain { --tone: var(--edge); } .in { --tone: var(--in); } .out { --tone: var(--out); }
  .cycle { --tone: var(--accent); } .cycle .line { stroke-dasharray: 6 4; }
  .bad { --tone: var(--bad); }
  .typing .line { stroke-dasharray: 5 4; }
  .box { position: absolute; padding: 8px 14px; text-align: start; background: var(--card); border: 1px solid var(--control); border-radius: 6px; }
  .box b { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 0.875rem; line-height: 1.35; }
  .box small, .chip small { color: var(--muted); font-size: 0.75rem; font-variant-numeric: tabular-nums; }
  .box i { position: absolute; right: 8px; bottom: 9px; padding: 0 5px; color: var(--muted); border: 1px solid var(--line); border-radius: 3px; font: 0.6875rem/1.5 var(--mono); }
  .count { position: absolute; padding: 0 6px; background: var(--ground); border: 1px solid var(--line); border-radius: 4px; font-size: 0.75rem; font-weight: 600; transform: translate(-50%, -50%); visibility: hidden; pointer-events: none; z-index: 1; }
  .count.own { visibility: visible; }
  .near .lines g:not(.own) { opacity: 0.15; }
  .near .box:not(.own) { color: var(--muted); border-color: var(--line); }
  .rest { flex: none; display: flex; flex-wrap: wrap; gap: 4px; align-items: center; padding: 8px 8px 4px; border-top: 1px solid var(--line); }
  .rest h3 { flex: 1 0 100%; color: var(--muted); font-size: 0.75rem; font-weight: 400; }
  .chip { display: inline-flex; gap: 6px; align-items: baseline; padding: 2px 8px; border-color: var(--line); border-radius: 6px; }
  .chip b { font-size: 0.78rem; font-weight: 500; }
  .three { flex: 1 0 auto; display: grid; grid-template-columns: minmax(0, 1fr) minmax(150px, 230px) minmax(0, 1fr); gap: 0 clamp(70px, 11%, 130px); align-items: center; padding: 8px 12px; }
  .column { min-width: 0; display: grid; gap: 6px; }
  .column h3 { font-size: 0.875rem; } .column h3 span { color: var(--muted); font-weight: 400; }
  .column h3::before { content: ""; display: inline-block; width: 10px; height: 10px; margin-inline-end: 7px; border-radius: 3px; background: var(--tone); }
  .column.near-1 { --tone: var(--in); } .column.near-2 { --tone: var(--near-2); } .column.near-3 { --tone: var(--near-3); }
  .column p { color: var(--muted); }
  .row { position: relative; display: flex; gap: 10px; align-items: center; justify-content: space-between; width: 100%; min-height: 38px; padding: 4px 12px; text-align: start; background: var(--card); border: 1px solid var(--line); border-radius: 6px; }
  .row b { min-width: 0; font: 0.78rem/1.35 var(--mono); overflow-wrap: anywhere; }
  .row small { color: var(--muted); font-size: 0.78rem; font-variant-numeric: tabular-nums; }
  .row em { flex: none; color: var(--bad-text); font-size: 0.75rem; font-style: normal; font-weight: 600; }
  .row.more { border-style: dashed; }
  .package-row b { font: 600 0.8125rem/1.35 var(--ui); }
  /* How much of the largest one it is. */
  .package-row::after { content: ""; position: absolute; left: 0; bottom: 0; width: var(--share); height: 3px; border-radius: 0 2px 2px 5px; background: var(--tone); }
  .row[aria-pressed=true] { border-color: var(--ink); box-shadow: inset 0 0 0 1px var(--ink); }
  .back { justify-self: start; min-height: 28px; padding: 0 8px; color: var(--muted); }
  .center { display: flex; flex-direction: column; justify-content: center; gap: 2px; padding: 14px 16px; color: var(--ground); background: var(--ink); border-radius: 8px; }
  .center > b { font-size: 1rem; line-height: 1.3; overflow-wrap: anywhere; }
  .center > small { font-size: 0.78rem; }
  .package-center, .center.light { color: var(--ink); background: var(--card); border: 1.5px solid var(--ink); }
  .package-center > small { margin-bottom: 8px; color: var(--muted); }
  .inside { display: flex; gap: 8px; justify-content: space-between; align-items: center; min-height: 32px; padding: 2px 8px; margin-inline: -8px; text-align: start; }
  .inside b { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font: 0.78rem/1.4 var(--mono); }
  .inside small { color: var(--muted); font-variant-numeric: tabular-nums; }
  .inside.all { justify-content: center; margin-top: 6px; border-color: var(--control); }
  .steps { flex: 1 0 auto; display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 0 28px; align-items: center; padding: 8px 12px; }
  .chain { display: flex; flex-direction: column; align-items: center; margin: auto; padding: 12px; }
  .chain .center { padding: 10px 16px; } .chain .center b { font: 600 0.8125rem/1.4 var(--mono); }
  .down { position: relative; height: 44px; } .down span { position: absolute; left: 30px; top: 11px; white-space: nowrap; color: var(--muted); font-size: 0.75rem; }

  #tip { position: fixed; z-index: 3; top: 0; left: 0; max-width: min(440px, calc(100% - 16px)); padding: 6px 10px; color: var(--ground); background: var(--ink);
    border-radius: 8px; font-size: 0.8125rem; pointer-events: none; overflow-wrap: anywhere; }
  #tip b { display: block; font: 600 0.8125rem/1.45 var(--mono); }

  #details { top: 12px; right: 12px; bottom: 12px; width: 352px; overflow-y: auto; overscroll-behavior: contain; padding: 18px 20px 24px; }
  #details h2.plain { margin: 0 0 6px; font-size: 1.125rem; line-height: 1.3; }
  #details ul + h2.plain { margin-top: 28px; }
  #details h2.plain + p { margin-bottom: 8px; }
  #details header { display: flex; gap: 8px; align-items: flex-start; }
  #details header h2 { flex: 1; min-width: 0; padding-top: 4px; font: 600 1rem/1.4 var(--mono); overflow-wrap: anywhere; outline: none; }
  #details header h2.plain { font-family: var(--ui); }
  #details header button { display: grid; place-items: center; flex: none; width: 32px; height: 32px; padding: 0; }
  #details h3 { margin: 24px 0 6px; font-size: 0.875rem; }
  #details h3 span, #details h2 span { color: var(--muted); font-weight: 400; font-variant-numeric: tabular-nums; }
  #details p { color: var(--muted); text-wrap: pretty; }
  #details .summary { margin-top: 10px; color: var(--ink); font-size: 1rem; }
  #impact { width: 100%; min-height: 40px; margin-top: 14px; padding: 6px 14px; font-weight: 600; border-color: var(--control); border-radius: 10px; }
  #impact.main { color: var(--on-accent); background: var(--accent); border-color: var(--accent); }
  #details .reach { margin: 20px 0 14px; color: var(--ink); }
  .reach strong { display: block; margin-bottom: 4px; font-size: 3.5rem; line-height: 1; font-weight: 700; letter-spacing: -0.03em; font-variant-numeric: tabular-nums; }
  .share { display: flex; gap: 2px; height: 12px; margin-bottom: 14px; }
  .share i { min-width: 3px; border-radius: 2px; }
  #details .share + p { margin-bottom: 16px; }
  #details summary { margin: 0 -8px; padding: 8px; border-radius: 8px; cursor: pointer; }
  #details summary h3 { display: inline; margin: 0; }
  #details ul { margin: 0 -8px; }
  #details li button { display: block; width: 100%; padding: 6px 8px; text-align: start; overflow-wrap: anywhere; }
  #details b { display: block; font: 0.78rem/1.45 var(--mono); }
  #details small { color: var(--muted); font-size: 0.75rem; }
  #details em { font-style: normal; font-size: 0.75rem; font-weight: 600; color: var(--bad-text); }
  .empty { position: fixed; inset: 0; display: grid; place-items: center; padding: 24px; color: var(--muted); text-align: center; }

  @media (hover: hover) {
    .box:hover, .row:is(button):hover, .chip:hover { border-color: var(--ink); }
    .crumbs button:hover, .inside:hover, .back:hover { background: var(--soft); }
    .tools button:hover, #details button:not(.main):hover, #details summary:hover, .tools label:hover { background: var(--soft); border-radius: 8px; }
    #results [role=option]:not([aria-selected=true]):hover { background: var(--soft); }
  }
  .tools button:active, #details button:not(.main):active { background: var(--line); }
  #impact.main:active { opacity: 0.85; }
  @media (prefers-reduced-motion: no-preference) {
    #details { transition: transform 0.35s cubic-bezier(0.2, 0, 0, 1); }
  }
  @media (max-width: 760px) {
    .bar { right: 12px; flex-wrap: wrap; gap: 6px 10px; padding: 8px 10px; }
    .name { flex: 1; min-width: 0; }
    .search { flex: 1 1 100%; }
    #results { width: 100%; }
    .keys, #note { display: none !important; }
    .three, .steps { display: flex; flex-direction: column; align-items: stretch; gap: 16px; }
    .dock { padding: 4px; }
    .open .dock { display: none; }
    #details { top: auto; left: 12px; width: auto; height: 46%; }
    @starting-style { #details { transform: translateY(40%); } }
  }
  @media (pointer: coarse) {
    .search { height: 46px; }
    .search input { font-size: 1rem; }
    .views button, .row:is(button), .inside, .chip, .crumbs button { min-height: 44px; }
    .tools button, #details header button { min-width: 44px; height: 44px; }
    #impact, .tools label, #details li button, #details summary { min-height: 44px; }
  }
</style>
</head>
<body data-mode="rest">
<canvas id="stage" aria-hidden="true"></canvas>
<header class="bar card">
  <svg class="mark" viewBox="95 186 834 650" aria-hidden="true"><path d="M439 190H576L758 526H597L503 349L258 832H99Z"/><path d="M466 591H793L924 832H741L660 675H424Z"/></svg>
  <div class="name">
    <h1>__TITLE__</h1>
    <p>__STATS__</p>
  </div>
  <div class="search" role="search">
    <svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M10.5,10.5 L14,14 M12,7 A5,5 0 1 1 2,7 A5,5 0 1 1 12,7"/></svg>
    <input id="search" type="search" placeholder="Find a module (press /)" aria-label="Find a module" role="combobox" aria-expanded="false" aria-controls="results" aria-autocomplete="list" autocomplete="off" spellcheck="false">
    <span id="found" role="status"></span>
    <div id="results" hidden></div>
  </div>
</header>
<main>
<div id="diagram" role="region" aria-label="Diagram" hidden></div>
<div id="map" role="region" aria-label="Modules by package">
__MAP__
</div>
</main>
<footer class="dock card">
  <div class="views" role="group" aria-label="View">
    <button id="view-diagram" type="button" aria-pressed="false">Diagram</button>
    <button id="view-map" type="button" aria-pressed="true">All modules</button>
  </div>
  <div class="tools">
    <button id="out" class="for-map" type="button" aria-label="Zoom out" title="Zoom out (-)"><svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M3,8 H13"/></svg></button>
    <button id="in" class="for-map" type="button" aria-label="Zoom in" title="Zoom in (+)"><svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M3,8 H13 M8,3 V13"/></svg></button>
    <button id="reset" type="button">Reset view</button>
    <label class="for-map"><input id="all" type="checkbox" __ALL__> Show all arrows</label>
    <button id="theme" type="button" aria-label="Switch between light and dark" title="Switch between light and dark"><svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M8,2 A6,6 0 1 0 8,14 Z" fill="currentColor"/><path d="M8,2 A6,6 0 0 1 8,14"/></svg></button>
  </div>
  <div id="note"></div>
  <div class="keys for-map">
    <div class="states">
    <p class="for-rest">In each package, bigger means imported by more modules.<span id="grouped"></span> Click a module to see its connections.</p>
    <p class="for-focus"><i class="key out"></i>it imports <i class="key in" style="margin-inline-start: 12px"></i>imports it</p>
    <p class="for-impact"><i class="key near-1"></i>imports it directly <i class="key near-2" style="margin-inline-start: 12px"></i>through 1 other <i class="key near-3" style="margin-inline-start: 12px"></i>through 2 or more</p>
    <p class="for-match"><i class="key match"></i>matches the search</p>
    </div>
__LEGEND__
  </div>
</footer>
<aside id="details" class="card" aria-label="Details" hidden></aside>
<div id="tip" role="tooltip" hidden></div>
<script id="imports" type="application/json">__IMPORTS__</script>
<script>
(function () {
  const $ = id => document.getElementById(id);
  const root = document.documentElement, stage = $("stage"), ctx = stage.getContext("2d");
  const details = $("details"), search = $("search"), found = $("found"), results = $("results"), all = $("all"), tip = $("tip");
  const imports = JSON.parse($("imports").textContent);
  const buttons = Array.from($("map").querySelectorAll(".module"));
  const boxes = Array.from($("map").querySelectorAll(".package"));
  const crowded = imports.length >= __CROWDED__;
  const showAllAtFirst = all.checked = all.defaultChecked;
  const still = matchMedia("(prefers-reduced-motion: reduce)"), narrow = matchMedia("(max-width: 760px)");
  const importsOf = new Map(), importersOf = new Map();
  imports.forEach(i => {
    importsOf.set(i.source, (importsOf.get(i.source) || 0) + 1);
    importersOf.set(i.target, (importersOf.get(i.target) || 0) + 1);
  });
  const mostImporters = Math.max(1, ...importersOf.values());

  // The hidden buttons are what the keyboard and screen readers use. Each one
  // has a tile on the map, and each package (or row of modules) has an area.
  const areas = (boxes.length ? boxes : Array.from($("map").querySelectorAll(".row"))).map((box, index) => {
    const heading = box.querySelector("h2");
    return { title: heading ? heading.textContent : "", index, tiles: Array.from(box.querySelectorAll(".module"), button => {
      const name = button.dataset.name, label = button.textContent;
      return { name, label, button, index, parts: label.split(/(?<=[^_.][_.])(?=[^_.])/), focused: button.classList.contains("focused"),
        importers: importersOf.get(name) || 0, x: 0, y: 0, w: 0, h: 0 };
    }) };
  });
  const tiles = areas.flatMap(area => area.tiles);
  const byName = new Map(tiles.map(t => [t.name, t]));
  const popular = tiles.filter(t => t.importers > 1).sort((a, b) => b.importers - a.importers).slice(0, 10);
  const sorted = tiles.slice().sort((a, b) => a.name < b.name ? -1 : 1);

  let selected = null, hovered = null, focused = null;
  // While the impact of the selected module is shown: the modules it reaches,
  // and the one of them whose way to the selected module is drawn.
  let impact = null, explained = null;
  let matches = [], current = -1, dismissed = false;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function number(n) { return n.toLocaleString("en"); }
  function plural(n, word) { return number(n) + " " + word + (n === 1 ? "" : "s"); }

  // --- Impact
  // The modules that import `name`, directly or through others: how many steps
  // away each is, and the import that is its first step on a shortest way.
  // Imports for type checking only are left out: they never run.
  function affectedBy(name) {
    const importers = new Map();
    imports.forEach(i => {
      if (i.typing) return;
      if (!importers.has(i.target)) importers.set(i.target, []);
      importers.get(i.target).push(i);
    });
    const affected = new Map(), queue = [name];
    for (const target of queue) {
      const steps = target === name ? 1 : affected.get(target).steps + 1;
      (importers.get(target) || []).forEach(i => {
        if (i.source === name || affected.has(i.source)) return;
        affected.set(i.source, { steps, next: i });
        queue.push(i.source);
      });
    }
    return affected;
  }
  // The imports that lead from an affected module to the changed one.
  function wayFrom(name, affected) {
    const way = [];
    for (let step = affected.get(name); step; step = affected.get(step.next.target)) way.push(step.next);
    return way;
  }

  // --- Arrows
  function shownImports() {
    if (impact) return explained ? wayFrom(explained, impact) : [];
    const focus = selected || (hovered && hovered.name);
    if (focus) {
      const own = imports.filter(i => i.source === focus || i.target === focus);
      // With more arrows than this, the colors are easier to read alone.
      return own.length <= 12 || all.checked ? own : own.filter(i => i.violation);
    }
    return imports.filter(i => all.checked || i.violation);
  }
  function middle(t) {
    const w = t.w * camera.k * camera.s, h = t.h * camera.k;
    return { x: t.x * camera.k * camera.s + camera.x + w / 2, y: t.y * camera.k + camera.y + h / 2, w, h };
  }
  // The part of a curve between the middles of two tiles that is outside both.
  function visible(a, b, cx, cy) {
    const mix = (p, q, t) => p + (q - p) * t;
    const point = t => [mix(mix(a.x, cx, t), mix(cx, b.x, t), t), mix(mix(a.y, cy, t), mix(cy, b.y, t), t)];
    const inside = (m, [x, y]) => Math.abs(x - m.x) < m.w / 2 + 1 && Math.abs(y - m.y) < m.h / 2 + 1;
    let start = 0, end = 1;
    while (start < 1 && inside(a, point(start))) start += 0.004;
    while (end > 0 && inside(b, point(end))) end -= 0.004;
    // Tiles that touch get a short arrow across their border.
    const length = Math.hypot(b.x - a.x, b.y - a.y), reach = Math.min(0.3, 20 / Math.max(length, 1));
    if ((end - start) * length < 26) { const half = (start + end) / 2; start = Math.max(0, half - reach); end = Math.min(1, half + reach); }
    const turn = [mix(mix(a.x, cx, start), mix(cx, b.x, start), end), mix(mix(a.y, cy, start), mix(cy, b.y, start), end)];
    return [point(start), turn, point(end)];
  }
  function drawArrows() {
    const focus = selected || (hovered && hovered.name), shown = shownImports();
    // Draw imports that break a rule last, so no other arrow hides them.
    shown.sort((a, b) => a.violation - b.violation);
    const faint = focus ? shown.length > 40 : crowded;
    shown.forEach(i => {
      const a = middle(byName.get(i.source)), b = middle(byName.get(i.target));
      // Bend every arrow to its left, so that two opposite ones stay apart.
      const [from, [cx, cy], to] = visible(a, b, (a.x + b.x) / 2 + (b.y - a.y) * 0.16, (a.y + b.y) / 2 - (b.x - a.x) * 0.16);
      const color = i.violation ? colors.bad : !focus ? colors.edge : i.source === focus && !impact ? colors.out : colors.in;
      ctx.globalAlpha = faint && !i.violation ? (shown.length > 2000 ? 0.06 : 0.22) : 1;
      ctx.beginPath();
      ctx.moveTo(...from);
      ctx.quadraticCurveTo(cx, cy, ...to);
      if (!faint || i.violation) { ctx.strokeStyle = colors.ground; ctx.lineWidth = 5; ctx.stroke(); }
      ctx.strokeStyle = color;
      ctx.lineWidth = i.violation ? 2.6 : 1.8;
      ctx.setLineDash(i.typing ? [5, 4] : []);
      ctx.stroke();
      ctx.setLineDash([]);
      if (faint && !i.violation) return;
      const angle = Math.atan2(to[1] - cy, to[0] - cx), size = i.violation ? 11 : 9;
      ctx.beginPath();
      ctx.moveTo(...to);
      [0.42, -0.42].forEach(turn => ctx.lineTo(to[0] - size * Math.cos(angle + turn), to[1] - size * Math.sin(angle + turn)));
      ctx.fillStyle = color;
      ctx.fill();
      if (i.count > 1) {
        const x = (from[0] + 2 * cx + to[0]) / 4, short = Math.hypot(to[0] - from[0], to[1] - from[1]) < 70;
        // Next to a short arrow, which it would hide.
        const y = (from[1] + 2 * cy + to[1]) / 4 - (short ? 20 : 0), text = String(i.count);
        ctx.font = "600 11px " + colors.ui;
        const w = ctx.measureText(text).width + 10;
        ctx.fillStyle = colors.card;
        round(x - w / 2, y - 9, w, 18, 9);
        ctx.fillStyle = colors.ink;
        ctx.textAlign = "center";
        ctx.fillText(text, x, y + 0.5);
        ctx.textAlign = "start";
      }
    });
    ctx.globalAlpha = 1;
  }

  // --- Where everything goes
  const title = 20, between = 6;
  let world = { w: 1, h: 1 };
  // The part of the window that the floating cards leave free.
  function free() {
    const top = document.querySelector(".bar").getBoundingClientRect().bottom + 10;
    const dock = document.querySelector(".dock").getBoundingClientRect(), panel = !details.hidden;
    const bottom = narrow.matches && panel ? innerHeight * 0.54 - 22 : (dock.height ? dock.top : innerHeight) - 10;
    return { x: 12, y: top, w: Math.max(80, innerWidth - 24 - (panel && !narrow.matches ? 364 : 0)), h: Math.max(80, bottom - top) };
  }
  // Fills a rectangle with tiles whose areas follow their weights (a squarified
  // treemap, after Bruls, Huizing and van Wijk), the heaviest at the top left.
  function fill(items, x, y, w, h) {
    items.sort((a, b) => b.weight - a.weight);
    let left = items.reduce((sum, t) => sum + t.weight, 0), start = 0;
    while (start < items.length) {
      const wide = w >= h, side = wide ? h : w, scale = w * h / left;
      let sum = 0, end = start, worst = Infinity;
      while (end < items.length) {
        const next = sum + items[end].weight, depth = next * scale / side;
        const ratio = Math.max(depth / (items[end].weight * scale / depth), items[start].weight * scale / depth / depth);
        if (ratio > worst) break;
        worst = ratio; sum = next; end++;
      }
      const depth = sum * scale / side;
      let along = 0;
      for (let i = start; i < end; i++) {
        const length = side * items[i].weight / sum;
        Object.assign(items[i], wide ? { x, y: y + along, w: depth, h: length } : { x: x + along, y, w: length, h: depth });
        along += length;
      }
      if (wide) { x += depth; w -= depth; } else { y += depth; h -= depth; }
      left -= sum; start = end;
    }
  }
  // The space a module needs for a name that is easy to read.
  const readable = 4200;
  // Arranges the modules of an area in a rectangle measured in pixels. When
  // there is no room to name them all, the least imported ones share a block.
  function tile(area, x, y, w, h) {
    const items = area.tiles.map(t => ({ t, weight: t.weight })).sort((a, b) => b.weight - a.weight);
    const room = Math.max(1, Math.floor(w * h / readable));
    const named = items.length <= room ? items : items.slice(0, Math.max(1, Math.floor(room * 0.8)));
    const others = items.slice(named.length);
    // The block is a column at the end, or a row below when there is more height.
    const column = w > h, least = column ? 48 / w : 24 / h;
    const part = others.length ? Math.max(0.2, Math.min(0.45, least)) : 0;
    const block = column ? { x: x + w * (1 - part), y, w: w * part, h } : { x, y: y + h * (1 - part), w, h: h * part };
    const wide = column ? w * (1 - part) : w, high = column ? h : h * (1 - part);
    const sum = named.reduce((total, item) => total + item.weight, 0);
    named.forEach(item => { item.weight = Math.max(item.weight / sum, Math.min(readable / (wide * high), 1 / named.length) * 0.8); });
    // Tiles are wider than high, as names are.
    const shape = 1.9;
    fill(named, 0, 0, wide / shape, high);
    named.forEach(item => { item.x = x + item.x * shape; item.w *= shape; item.y += y; });
    if (others.length) fill(others, block.x + 1, block.y + 1, block.w - 2, block.h - 2);
    const hidden = new Set(others.map(item => item.t));
    return { places: new Map(items.map(({ t, x, y, w, h }) => [t, { x, y, w, h }])), hidden, block: others.length ? block : null };
  }
  // Packages go in lines, in the order of the page: each one comes before the
  // ones it imports, except in cycles.
  function arrange() {
    const was = details.hidden;
    details.hidden = narrow.matches;
    const { w, h } = free();
    details.hidden = was;
    world = { w, h };
    tiles.forEach(t => { t.weight = (1 + t.importers) ** 0.8; });
    const sums = areas.map(area => area.tiles.reduce((sum, t) => sum + t.weight, 0));
    // Small packages get room for a name.
    const least = sums.reduce((a, b) => a + b, 0) * (boxes.length ? Math.min(0.006, 0.4 / areas.length) : Math.min(0.07, 0.6 / areas.length));
    const weights = sums.map(sum => Math.max(sum, least)), total = weights.reduce((a, b) => a + b, 0), scale = w * h / total;
    const ratio = line => {
      const height = line.reduce((sum, i) => sum + weights[i], 0) * scale / w;
      return line.reduce((sum, i) => { const r = weights[i] * scale / height / height / 1.5; return sum + Math.max(r, 1 / r); }, 0) / line.length;
    };
    // Every package is at least as wide as its name.
    const needs = areas.map(area => area.title ? Math.max(72, Math.min(200, width(area.title) * 12 + 24)) : 0);
    const need = line => line.reduce((sum, i) => sum + needs[i], 0);
    const rows = [];
    areas.forEach((area, i) => {
      const line = rows[rows.length - 1];
      if (line && area.title && need(line.concat(i)) <= w && ratio(line.concat(i)) <= ratio(line)) line.push(i); else rows.push([i]);
    });
    // No line is lower than a title and a name need.
    const lowest = Math.min(56, h / rows.length);
    let heights = rows.map(line => line.reduce((sum, i) => sum + weights[i], 0) * scale / w);
    const spare = heights.reduce((sum, high) => sum + Math.max(0, high - lowest), 0);
    heights = heights.map(high => lowest + Math.max(0, high - lowest) * (h - lowest * rows.length) / (spare || 1));
    let y = 0;
    rows.forEach((line, index) => {
      const height = heights[index], sum = line.reduce((total, i) => total + weights[i], 0), extra = w - need(line);
      let x = 0;
      line.forEach(i => {
        const area = areas[i], wide = needs[i] + extra * weights[i] / sum, gap = Math.min(between, wide / 8, height / 8);
        Object.assign(area, { x: x + gap / 2, y: y + gap / 2, w: wide - gap, h: height - gap });
        area.title_h = area.title && area.h > 34 ? title : 0;
        settleIn(area, placesIn(area, 1));
        x += wide;
      });
      y += height;
    });
  }
  function settleIn(area, arranged) {
    arranged.places.forEach((place, t) => Object.assign(t, place));
    Object.assign(area, { hidden: arranged.hidden, block: arranged.block });
  }

  // --- The camera
  // `s` narrows the map, so that it fills what the panel leaves free.
  let camera = { x: 0, y: 0, k: 1, s: 1 }, flight = null, atHome = true;
  function home() {
    const room = free(), k = room.h / world.h;
    return { k, s: room.w / world.w / k, x: room.x, y: room.y };
  }
  // `changes` are the areas whose modules are arranged anew on the way.
  function fly(to, changes = new Map()) {
    settle();
    const moves = [];
    changes.forEach((arranged, area) => {
      arranged.places.forEach((place, t) => moves.push([t, { x: t.x, y: t.y, w: t.w, h: t.h }, place]));
      Object.assign(area, { hidden: arranged.hidden, block: arranged.block });
    });
    flight = { from: { ...camera }, to, moves, start: still.matches ? -Infinity : performance.now() };
    if (still.matches) { settle(); camera = to; }
    hideTip();
    refresh();
  }
  // Ends a flight where it is, with the tiles in their new places.
  function settle() {
    if (flight) flight.moves.forEach(([t, , to]) => Object.assign(t, to));
    flight = null;
  }
  // The modules of an area as they look right with the map `k` times larger and
  // narrowed by `s`.
  function placesIn(area, s, k = 1) {
    const pad = area.title ? Math.min(3, area.w / 16, area.h / 16) : 0, top = area.title_h ? Math.min(area.title_h, 36 / k) : pad;
    const arranged = tile(area, 0, 0, (area.w * s * k) - 2 * pad * k, (area.h - pad - top) * k);
    const back = ({ x, y, w, h }) => ({ x: area.x + (x / k + pad) / s, y: area.y + top + y / k, w: w / k / s, h: h / k });
    arranged.places.forEach((place, t) => arranged.places.set(t, back(place)));
    if (arranged.block) arranged.block = back(arranged.block);
    return arranged;
  }
  function goHome() {
    atHome = true;
    const to = home();
    fly(to, new Map(areas.map(area => [area, placesIn(area, to.s, to.k)])));
  }
  function zoom(by, x, y) {
    const from = flight ? flight.to : camera, least = home().k, k = Math.max(least, Math.min(from.k * by, least * 60));
    if (k <= least * 1.001) { if (!atHome) goHome(); return null; }
    atHome = false;
    return { k, s: from.s, x: x - (x - from.x) * k / from.k, y: y - (y - from.y) * k / from.k };
  }
  function zoomBy(by) {
    const room = free(), to = zoom(by, room.x + room.w / 2, room.y + room.h / 2);
    if (to) fly(to);
  }
  // Fills the window with one package, and arranges its modules to fit it.
  function flyTo(area) {
    settle();
    const room = free(), k = room.h / area.h, s = room.w / area.w / k;
    const changes = new Map([[area, placesIn(area, s, k)]]);
    atHome = false;
    fly({ k, s, x: room.x - area.x * k * s, y: room.y - area.y * k }, changes);
  }
  // Fits the whole map again when the cards around it have changed.
  function stayHome() {
    const to = home(), now = flight ? flight.to : camera;
    if (["x", "y", "k", "s"].some(key => Math.abs(to[key] - now[key]) > 0.001)) goHome();
  }
  // Moves the map only when the tile is out of sight.
  function keepInSight(t) {
    if (atHome) { stayHome(); return; }
    const to = flight ? flight.to : camera, room = free();
    const x = (t.x + t.w / 2) * to.k * to.s + to.x, y = (t.y + t.h / 2) * to.k + to.y;
    if (x > room.x && x < room.x + room.w && y > room.y && y < room.y + room.h) return;
    fly({ k: to.k, s: to.s, x: to.x + room.x + room.w / 2 - x, y: to.y + room.y + room.h / 2 - y });
  }

  // --- Colors
  let colors = {};
  const hues = [262, 168, 318, 205, 130, 290, 352];
  function readColors() {
    const style = getComputedStyle(root);
    ["ink", "muted", "ground", "card", "edge", "dim", "on-dim", "bad", "out", "on-out", "in", "on-in", "near-2", "on-near-2", "near-3", "on-near-3", "accent", "on-accent", "ui", "mono"]
      .forEach(name => { colors[name] = style.getPropertyValue("--" + name).trim(); });
    colors.dark = root.dataset.theme === "dark";
  }
  // A color for each package only helps while the colors do not repeat.
  function hueOf(index) { return hues[areas.length <= hues.length ? index : 0]; }
  // At first each package has a hue, and modules that many others import are stronger.
  function restColor(t) {
    const share = Math.log(1 + t.importers) / Math.log(1 + mostImporters), hue = hueOf(t.index);
    const light = colors.dark ? 0.34 + 0.38 * share : 0.9 - 0.4 * share, chroma = (colors.dark ? 0.06 : 0.045) + 0.1 * share;
    return ["oklch(" + light.toFixed(3) + " " + chroma.toFixed(3) + " " + hue + ")", light > 0.585 ? "#0b0d12" : "#ffffff"];
  }
  let changed = 0, lasting = 0;
  // Gives every tile the color of what is selected now, and remembers the last one to fade from.
  function paint(spread) {
    const out = new Set(), into = new Set(), matching = new Set(matches);
    if (selected && !impact) imports.forEach(i => {
      if (i.source === selected) out.add(i.target);
      if (i.target === selected) into.add(i.source);
    });
    lasting = 0;
    tiles.forEach(t => {
      const step = impact && impact.get(t.name);
      let next = [colors.dim, colors["on-dim"]];
      t.delay = 0;
      if (t.name === selected) next = [colors.ink, colors.ground];
      else if (step) {
        next = step.steps === 1 ? [colors.in, colors["on-in"]] : step.steps === 2 ? [colors["near-2"], colors["on-near-2"]] : [colors["near-3"], colors["on-near-3"]];
        if (spread) t.delay = Math.min(step.steps, 9) * 110;
      } else if (out.has(t.name)) next = [colors.out, colors["on-out"]];
      else if (into.has(t.name)) next = [colors.in, colors["on-in"]];
      else if (!selected && matches.length) { if (matching.has(t)) next = [colors.accent, colors["on-accent"]]; }
      else if (!selected) next = restColor(t);
      t.both = out.has(t.name) && into.has(t.name);
      t.last = t.color || next;
      t.color = next;
      lasting = Math.max(lasting, t.delay + 200);
      const pressed = String(t.name === selected);
      if (t.button.getAttribute("aria-pressed") !== pressed) t.button.setAttribute("aria-pressed", pressed);
    });
    changed = still.matches ? -Infinity : performance.now();
    document.body.dataset.mode = impact ? "impact" : selected ? "focus" : matches.length ? "match" : "rest";
    refresh();
  }

  // --- Drawing
  let asked = 0;
  function refresh() { if (!asked) asked = requestAnimationFrame(draw); }
  function round(x, y, w, h, r) {
    if (w < 7 || h < 7) { ctx.fillRect(x, y, w, h); return; }
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, Math.min(r, w / 4, h / 4));
    ctx.fill();
  }
  const widths = new Map();
  // The width of a text at a font size of 1px.
  function width(text) {
    if (!widths.has(text)) {
      const font = ctx.font;
      ctx.font = "600 100px " + colors.ui;
      widths.set(text, ctx.measureText(text).width / 100);
      ctx.font = font;
    }
    return widths.get(text);
  }
  // The largest way to write a name in a tile: in one line, or broken at _ and dots.
  function write(t, x, y, w, h, color) {
    if (fit(t, t.parts, x, y, w, h, color)) return;
    // Only the last part of a name that is too long, cut if it has to be.
    let last = t.label.slice(t.label.lastIndexOf(".") + 1);
    if (fit(t, last.split(/(?<=[^_]_)(?=[^_])/), x, y, w, h, color) || h < 18 || w < 40) return;
    while (last.length > 2 && width(last + "…") * 11 > w - 10) last = last.slice(0, -1);
    ctx.fillStyle = color;
    ctx.font = "600 11px " + colors.ui;
    ctx.fillText(last + "…", x + 6, y + Math.min(13, h / 2));
  }
  function fit(t, parts, x, y, w, h, color) {
    const room = w - 12, high = h - Math.min(10, h / 4);
    if (room < 22 || high < 12) return false;
    let best = { size: 0 };
    for (let count = 1; count <= Math.min(3, parts.length); count++) {
      const lines = [];
      const aim = width(parts.join("")) / count;
      parts.forEach(part => {
        const last = lines.length - 1;
        if (last >= 0 && (lines.length === count || width(lines[last] + part) <= aim * 1.25)) lines[last] += part; else lines.push(part);
      });
      const size = Math.min(26, room / Math.max(...lines.map(width)), high / lines.length / 1.12);
      if (size > best.size * 1.15) best = { size, lines };
    }
    if (best.size < 11) return false;
    const size = Math.min(best.size, 11 + Math.sqrt(w * h) / 14), edge = Math.min(6, (h - size * best.lines.length * 1.12) / 2);
    ctx.fillStyle = color;
    ctx.font = "600 " + size.toFixed(1) + "px " + colors.ui;
    best.lines.forEach((line, i) => ctx.fillText(line, x + 6, y + edge + size * (0.56 + i * 1.12)));
    const below = y + 6 + size * best.lines.length * 1.12 + 4;
    if (below + 16 < y + h && t.importers && room > 78) {
      ctx.font = "500 12px " + colors.ui;
      ctx.fillText("used by " + number(t.importers), x + 6, below + 7);
    }
    return true;
  }
  function outline(t, color, size) {
    const m = middle(t);
    ctx.lineWidth = size;
    ctx.strokeStyle = color;
    ctx.beginPath();
    ctx.roundRect(m.x - m.w / 2 - 1, m.y - m.h / 2 - 1, m.w + 2, m.h + 2, Math.min(6, m.w / 3, m.h / 3) + 1);
    ctx.stroke();
  }
  function flag(t) {
    const m = middle(t);
    ctx.font = "600 12px " + colors.mono;
    const w = ctx.measureText(t.name).width + 16, x = Math.max(8, Math.min(m.x - w / 2, innerWidth - w - 8));
    const above = m.y - m.h / 2 - 32, y = above > 4 ? above : m.y + m.h / 2 + 8;
    ctx.fillStyle = colors.ground;
    round(x - 2, y - 2, w + 4, 28, 8);
    ctx.fillStyle = colors.ink;
    round(x, y, w, 24, 6);
    ctx.fillStyle = colors.ground;
    ctx.fillText(t.name, x + 8, y + 12.5);
  }
  function draw(now) {
    asked = 0;
    if (view !== "map") return;
    const ratio = devicePixelRatio || 1;
    if (flight) {
      const time = Math.max(0, Math.min(1, (now - flight.start) / 480)), ease = 1 - (1 - time) ** 4, { from, to } = flight;
      // Zoom by equal factors in equal times, so that it feels even.
      const k = from.k * (to.k / from.k) ** ease, share = Math.abs(to.k - from.k) < 1e-6 ? ease : (k - from.k) / (to.k - from.k);
      camera = { k, s: from.s + (to.s - from.s) * ease, x: from.x + (to.x - from.x) * share, y: from.y + (to.y - from.y) * share };
      flight.moves.forEach(([t, was, will]) => ["x", "y", "w", "h"].forEach(key => { t[key] = was[key] + (will[key] - was[key]) * ease; }));
      if (time === 1) { settle(); camera = to; }
    }
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.fillStyle = colors.ground;
    ctx.fillRect(0, 0, innerWidth, innerHeight);
    ctx.textBaseline = "middle";
    const age = now - changed, { x: cx, y: cy, k } = camera, kx = k * camera.s;
    const quiet = selected || matches.length, names = [];
    areas.forEach(area => {
      const x = area.x * kx + cx, y = area.y * k + cy, w = area.w * kx, h = area.h * k;
      if (x > innerWidth || y > innerHeight || x + w < 0 || y + h < 0) return;
      const hue = hueOf(area.index);
      if (area.title) {
        ctx.fillStyle = quiet ? "oklch(" + (colors.dark ? "0.19 0.01 " : "0.965 0.005 ") + "262)" : "oklch(" + (colors.dark ? "0.22 0.045 " : "0.95 0.03 ") + hue + ")";
        round(x, y, w, h, 10);
      }
      // While nothing is selected, the modules without a name are one block.
      const first = area.tiles.find(t => area.hidden.has(t)), block = area.block;
      const grouped = !quiet && block && !flight && first && Math.min(...[first.w * kx / 44, first.h * k / 18]) < 1;
      area.grouped = grouped;
      if (grouped) {
        const bx = block.x * kx + cx, by = block.y * k + cy, bw = block.w * kx, bh = block.h * k;
        ctx.fillStyle = colors.card;
        round(bx + 1, by + 1, bw - 2, bh - 2, 6);
        names.push(() => {
          const text = "+" + number(area.hidden.size), size = Math.min(16, (bw - 10) / width(text), bh * 0.7);
          if (size < 10) return;
          ctx.fillStyle = colors.muted;
          ctx.font = "600 " + size + "px " + colors.ui;
          const long = width(text + " more") * size < bw - 14;
          ctx.fillText(long ? text + " more" : text, bx + 6, by + Math.min(bh / 2, size * 0.56 + 7));
        });
      }
      area.tiles.forEach(t => {
        if (grouped && area.hidden.has(t) && t !== focused) return;
        const tx = t.x * kx + cx, ty = t.y * k + cy, tw = t.w * kx, th = t.h * k;
        if (tx > innerWidth || ty > innerHeight || tx + tw < 0 || ty + th < 0) return;
        const inset = Math.min(1, tw / 10, th / 10), fade = Math.max(0, Math.min(1, (age - t.delay) / 200));
        if (fade < 1) { ctx.fillStyle = t.last[0]; round(tx + inset, ty + inset, tw - 2 * inset, th - 2 * inset, 6); }
        if (fade > 0) {
          ctx.globalAlpha = fade;
          ctx.fillStyle = t.color[0];
          round(tx + inset, ty + inset, tw - 2 * inset, th - 2 * inset, 6);
          if (t.both) { ctx.fillStyle = colors.in; ctx.fillRect(tx + inset + 3, ty + th - inset - Math.min(6, th / 3), tw - 2 * inset - 6, Math.min(4, th / 4)); }
          ctx.globalAlpha = 1;
        }
        if (tw > 34 && th > 15) names.push(() => write(t, tx, ty, tw, th, fade > 0.5 ? t.color[1] : t.last[1]));
      });
      if (area.title_h) names.push(() => {
        // The title stays in sight while any of the package is.
        const high = Math.min(title * k, 34), size = Math.max(10.5, Math.min(12 * Math.sqrt(k), 18, (w - 14) / width(area.title)));
        const ty = Math.min(Math.max(y, 0), y + h - high);
        if (ty > y) { ctx.fillStyle = colors.card; round(x, ty, w, high, 0); }
        let text = area.title, count = impact ? number(area.tiles.filter(t => impact.has(t.name)).length) + "/" + number(area.tiles.length) : number(area.tiles.length);
        ctx.font = "600 " + size + "px " + colors.ui;
        const room = w - 16, lead = Math.max(x, 0) + 8;
        if (width(text) * size > room) {
          // Names of sibling packages differ at their end, so drop words from the start.
          const words = text.split(/(?<=[_.])/);
          while (words.length > 1 && width("…" + words.join("")) * size > room) words.shift();
          const start = words.join("").length < text.length ? "…" : "";
          text = words.join("");
          let end = "";
          while (text.length > 1 && width(start + text + end) * size > room) { text = text.slice(0, -1); end = "…"; }
          text = start + text + end;
        }
        ctx.fillStyle = colors.ink;
        if (room > 16) ctx.fillText(text, lead, ty + high / 2);
        const used = width(text) * size + 8;
        ctx.font = "400 " + size * 0.92 + "px " + colors.ui;
        if (used + ctx.measureText(count).width < room) { ctx.fillStyle = colors.muted; ctx.fillText(count, lead + used, ty + high / 2); }
      });
    });
    // Thousands of arrows wait until the map is still.
    if (imports.length < 2000 || !(flight || moving || stage.classList.contains("moving"))) drawArrows();
    // Above the arrows, which would cross the names out.
    names.forEach(write => write());
    if (impact && explained) wayFrom(explained, impact).forEach(i => outline(byName.get(i.source), colors.ink, 2.5));
    tiles.forEach(t => { if (t.focused) outline(t, colors.ink, 2); });
    if (hovered) outline(hovered, colors.ink, 2);
    if (focused) { outline(focused, colors.ground, 6); outline(focused, colors.accent, 3); }
    if (selected) { outline(byName.get(selected), colors.ground, 5); outline(byName.get(selected), colors.ink, 2.5); flag(byName.get(selected)); }
    if (flight || age < lasting) refresh();
  }

  let moving = 0;
  function busy() {
    clearTimeout(moving);
    moving = setTimeout(() => { moving = 0; refresh(); }, 160);
  }

  // --- Selecting
  const opened = new Map();
  function select(name) {
    selected = name;
    impact = explained = null;
    opened.clear();
    hideTip();
    if (name) { setStop(byName.get(name)); currentGroup = byName.get(name).group; link = null; spreadOut = {}; }
    describe();
    paint();
    if (name) keepInSight(byName.get(name)); else if (atHome) stayHome();
  }
  function showImpact(on) {
    impact = on ? affectedBy(selected) : null;
    spreadOut = {};
    explained = null;
    opened.clear();
    describe();
    paint(on);
    // The whole map shows how far it goes.
    if (atHome) stayHome(); else if (on) goHome();
    details.querySelector("#impact").focus();
  }
  function explain(name) {
    explained = name;
    describe();
    refresh();
    if (name) keepInSight(byName.get(name));
  }

  // --- The name of the module under the pointer or with the keyboard focus
  function showTip(t) {
    const step = impact && impact.get(t.name);
    const facts = !impact || t.name === selected ? "Imports " + number(importsOf.get(t.name) || 0) + ", imported by " + number(t.importers)
      : !step ? "Not affected" : step.steps === 1 ? "Imports it directly" : "Affected through " + plural(step.steps - 1, "other module");
    showText(t, t.name, facts);
  }
  function showText(rectangle, name, facts) {
    tip.replaceChildren(element("b", name), facts);
    tip.hidden = false;
    const m = middle(rectangle), box = tip.getBoundingClientRect();
    const left = Math.max(8, Math.min(m.x - box.width / 2, innerWidth - box.width - 8));
    const top = m.y - m.h / 2 - box.height - 8 < 8 ? Math.min(m.y + m.h / 2 + 8, innerHeight - box.height - 8) : m.y - m.h / 2 - box.height - 8;
    tip.style.transform = "translate(" + Math.round(left) + "px," + Math.round(top) + "px)";
  }
  function hideTip() { tip.hidden = true; }

  // --- Pointer
  function at(ev) {
    const x = (ev.clientX - camera.x) / camera.k / camera.s, y = (ev.clientY - camera.y) / camera.k;
    const area = areas.find(a => x >= a.x && x <= a.x + a.w && y >= a.y && y <= a.y + a.h);
    if (!area) return {};
    return { area, tile: area.tiles.find(t => x >= t.x && x <= t.x + t.w && y >= t.y && y <= t.y + t.h) };
  }
  function hover(t, area) {
    if (t && area && area.grouped && area.hidden.has(t)) {
      if (hovered) { hovered = null; refresh(); }
      showText(area.block, plural(area.hidden.size, "more module"), "Click to open " + (area.title || "them"));
      return;
    }
    if (!t && !tip.hidden && !hovered) hideTip();
    if (hovered === t) return;
    hovered = t || null;
    if (t) showTip(t); else hideTip();
    refresh();
  }
  const pointers = new Map();
  let moved = 0;
  stage.addEventListener("pointerdown", ev => {
    stage.setPointerCapture(ev.pointerId);
    pointers.set(ev.pointerId, [ev.clientX, ev.clientY]);
    if (pointers.size === 1) moved = 0;
    closeResults();
  });
  stage.addEventListener("pointermove", ev => {
    const last = pointers.get(ev.pointerId);
    if (!last) {
      const { tile, area } = at(ev);
      stage.classList.toggle("over", !!area);
      if (ev.pointerType !== "touch") hover(tile, area);
      return;
    }
    const others = Array.from(pointers).filter(([id]) => id !== ev.pointerId).map(([, p]) => p);
    pointers.set(ev.pointerId, [ev.clientX, ev.clientY]);
    const dx = ev.clientX - last[0], dy = ev.clientY - last[1];
    moved += Math.hypot(dx, dy);
    if (moved < 5) return;
    hover(null);
    stage.classList.add("moving");
    if (others.length) {
      const [o] = others, before = Math.hypot(last[0] - o[0], last[1] - o[1]), after = Math.hypot(ev.clientX - o[0], ev.clientY - o[1]);
      const to = zoom(after / Math.max(before, 1), (ev.clientX + o[0]) / 2, (ev.clientY + o[1]) / 2);
      if (to) { settle(); camera = to; }
    } else {
      settle();
      atHome = false;
      camera = { ...camera, x: camera.x + dx, y: camera.y + dy };
    }
    refresh();
  });
  function release(ev) {
    pointers.delete(ev.pointerId);
    if (!pointers.size) { stage.classList.remove("moving"); refresh(); }
  }
  stage.addEventListener("pointercancel", release);
  stage.addEventListener("pointerup", ev => {
    release(ev);
    if (moved >= 5 || ev.button) return;
    const { tile, area } = at(ev);
    if (tile && area.grouped && area.hidden.has(tile)) {
      const inside = area.w * camera.k * camera.s > free().w * 0.9, to = inside && zoom(2.2, ev.clientX, ev.clientY);
      if (to) fly(to); else flyTo(area);
      return;
    }
    if (!tile) { if (area) flyTo(area); else if (selected) select(null); return; }
    if (impact && impact.has(tile.name)) { explain(tile.name === explained ? null : tile.name); setStop(tile); }
    else select(tile.name === selected ? null : tile.name);
  });
  stage.addEventListener("pointerleave", () => hover(null));
  stage.addEventListener("wheel", ev => {
    ev.preventDefault();
    const lines = ev.deltaMode === 1 ? 32 : 1, to = zoom(Math.exp(-ev.deltaY * lines * (ev.ctrlKey ? 0.01 : 0.0018)), ev.clientX, ev.clientY);
    hover(null);
    if (to) { settle(); camera = to; busy(); refresh(); }
  }, { passive: false });

  // --- Keyboard
  // The map is a single Tab stop. The arrow keys move between its modules.
  let stop = tiles[0];
  function setStop(t) {
    stop.button.tabIndex = -1;
    stop = t;
    stop.button.tabIndex = 0;
  }
  function neighbor(t, key) {
    const way = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowDown: [0, 1], ArrowUp: [0, -1] }[key];
    if (key === "Home") return tiles[0];
    if (key === "End") return tiles[tiles.length - 1];
    if (!way) return;
    const x = t.x + t.w / 2, y = t.y + t.h / 2;
    let best, least = Infinity;
    tiles.forEach(other => {
      const dx = other.x + other.w / 2 - x, dy = other.y + other.h / 2 - y;
      const ahead = dx * way[0] + dy * way[1], aside = Math.abs(dx * way[1] + dy * way[0]);
      if (other === t || ahead <= 0.5 || aside > ahead * 2) return;
      if (ahead + 2 * aside < least) { least = ahead + 2 * aside; best = other; }
    });
    return best;
  }
  tiles.forEach(t => {
    const { button, name, label } = t;
    button.tabIndex = t === stop ? 0 : -1;
    button.removeAttribute("title");
    button.setAttribute("aria-label", name.endsWith(label) ? name : name + ", " + label);
    button.addEventListener("click", () => {
      if (impact && impact.has(name)) explain(name === explained ? null : name); else select(name === selected ? null : name);
    });
    button.addEventListener("focus", () => {
      setStop(t);
      focused = t;
      keepInSight(t);
      // The map may still be moving.
      setTimeout(() => { if (focused === t) showTip(t); }, flight ? 500 : 0);
    });
    button.addEventListener("blur", () => { focused = null; hideTip(); refresh(); });
  });
  $("map").addEventListener("keydown", ev => {
    const to = focused && !ev.ctrlKey && !ev.metaKey && !ev.altKey && neighbor(focused, ev.key);
    if (!to) return;
    ev.preventDefault();
    to.button.focus({ preventScroll: true });
  });

  // --- The panel
  function heading(title, count, key) {
    const h3 = element("h3");
    if (key) h3.appendChild(element("i", "", "key " + key));
    h3.append(title + " ");
    if (count !== undefined) h3.appendChild(element("span", number(count)));
    return h3;
  }
  function section(title, count, key) { details.appendChild(heading(title, count, key)); }
  function breakable(node, name) { name.split(/(?<=[._])(?=[^._])/).forEach(part => node.append(part, element("wbr"))); return node; }
  function list(items, empty, parent = details) {
    if (!items.length) { if (empty) parent.appendChild(element("p", empty)); return; }
    const rows = element("ul");
    items.forEach(item => {
      const button = element("button");
      button.type = "button";
      button.title = (item.places || []).join("\n");
      item.names.forEach(name => breakable(button.appendChild(element("b")), name));
      if (item.violation) button.appendChild(element("em", "Breaks a rule "));
      if (item.note) button.appendChild(element("small", item.note));
      button.addEventListener("click", () => {
        if (impact && item.go !== selected) explain(item.go); else select(item.go);
        details.querySelector("h2").focus();
      });
      rows.appendChild(element("li")).appendChild(button);
    });
    parent.appendChild(rows);
  }
  function note(i) {
    return [i.typing && "Type checking only", i.count > 1 && i.count + " imports", i.places[0]].filter(Boolean).join(", ");
  }
  function describe() {
    const broken = imports.filter(i => i.violation);
    details.replaceChildren();
    details.scrollTop = 0;
    details.hidden = narrow.matches && !selected && (!broken.length || dismissed);
    document.body.classList.toggle("open", !details.hidden);
    if (selected) describeModule(selected);
    else if (view === "diagram" && link) describeLink(link);
    else if (view === "diagram" && currentGroup) describeGroup(currentGroup);
    else if (!details.hidden) describeStart(broken);
    showDiagram();
  }
  function describeGroup(group) {
    top(breakable(element("h2"), group.title), () => openGroup(null));
    details.append(element("p", "The modules in it that others import the most. Click one to open it, or click a package next to the diagram to see the imports between the two."));
    list(group.tiles.slice().sort((a, b) => b.importers - a.importers || (a.name < b.name ? -1 : 1)).slice(0, 50).map(t => ({ names: [t.name], go: t.name, note: "Imported by " + plural(t.importers, "module") })), "");
  }
  function describeLink(l) {
    const title = breakable(element("h2"), l.from.title + " → " + l.to.title), back = links.get(l.to.index + ">" + l.from.index);
    top(title, () => openGroup(l.from));
    details.append(element("p", plural(l.count, "import") + " from " + l.from.title + " to " + l.to.title + "." + (back ? " The other way: " + number(back.count) + "." : ""), "summary"));
    list(l.imports.slice().sort((a, b) => b.violation - a.violation).slice(0, 100).map(i => ({ ...i, names: [i.source, "→ " + i.target], go: i.source, note: note(i) })), "");
    if (l.count > 100) details.append(element("p", "These are the first 100."));
  }
  function top(title, close) {
    const header = element("header"), button = element("button");
    title.tabIndex = -1;
    button.type = "button";
    button.title = "Close (Esc)";
    button.setAttribute("aria-label", "Close");
    button.innerHTML = '<svg class="icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M4,4 L12,12 M12,4 L4,12"/></svg>';
    button.addEventListener("click", close);
    header.append(title, button);
    details.appendChild(header);
  }
  // What to look at first, in words.
  function describeStart(broken) {
    if (broken.length) {
      const title = element("h2", "Imports that break a rule ", "plain");
      title.appendChild(element("span", number(broken.length)));
      if (narrow.matches) top(title, () => { dismissed = true; select(null); search.focus(); });
      else { title.tabIndex = -1; details.appendChild(title); }
      list(broken.map(i => ({ places: i.places, names: [i.source, "→ " + i.target], go: i.source, note: note(i) })));
      if (narrow.matches) return;
    }
    const title = element("h2", "Start here", "plain");
    title.tabIndex = -1;
    details.append(title, element("p", popular.length ? "These modules are imported the most, so a change to them can reach the furthest. Click one to see what depends on it."
      : "Click a module to see what it imports and what imports it."));
    list(popular.map(t => ({ names: [t.name], go: t.name, note: "Imported by " + plural(t.importers, "module") })), "");
    if (view === "diagram" && pairs.length) {
      details.append(element("h2", "Packages that import each other", "plain"), element("p", "The pairs with the fewest imports to remove come first."));
      const rows = element("ul");
      pairs.slice(0, 5).forEach(({ few, many }) => {
        const button = press("", [element("b", few.from.title + " → " + few.to.title), element("small", plural(few.running, "import") + " this way, " + number(many.running) + " back")], () => openLink(few));
        rows.appendChild(element("li")).append(button);
      });
      details.append(rows);
    }
  }
  function describeModule(name) {
    top(breakable(element("h2"), name), () => { select(null); (view === "map" ? byName.get(name).button : diagram.querySelector("[aria-current]")).focus({ preventScroll: true }); });
    const reach = affectedBy(name).size;
    if (!impact) details.appendChild(element("p", !reach ? "No other module depends on it when the code runs." :
      "A change here can affect " + plural(reach, "other module") + ".", "summary"));
    if (reach) {
      const button = element("button", impact ? "Back to imports" : "Show impact", impact ? "" : "main");
      button.id = "impact";
      button.type = "button";
      button.addEventListener("click", () => showImpact(!impact));
      details.appendChild(button);
    }
    if (impact) { describeImpact(name); return; }
    const out = imports.filter(i => i.source === name), into = imports.filter(i => i.target === name);
    section("Imports", out.length, "out");
    list(out.map(i => ({ ...i, names: [i.target], go: i.target, note: note(i) })), "It imports no other module in this graph.");
    section("Imported by", into.length, "in");
    list(into.map(i => ({ ...i, names: [i.source], go: i.source, note: note(i) })), "No other module in this graph imports it.");
  }
  function describeImpact(name) {
    const reached = boxes.length ? areas.filter(area => area.tiles.some(t => impact.has(t.name))).length : 0;
    const reach = element("p", "", "reach");
    reach.append(element("strong", number(impact.size)), "of the " + number(tiles.length - 1) + " other modules can be affected by changing it" +
      (reached ? ", in " + plural(reached, "package") : "") + ".");
    details.appendChild(reach);
    const groups = [];
    impact.forEach(({ steps }, n) => (groups[steps - 1] = groups[steps - 1] || []).push(n));
    const share = element("div", "", "share");
    share.setAttribute("aria-hidden", "true");
    groups.forEach((names, index) => { share.appendChild(element("i", "", "near-" + Math.min(index + 1, 3))).style.flex = names.length + " 0 0"; });
    details.appendChild(share);
    details.appendChild(element("p", "This follows imports, so it shows what could break, not what will. Imports for type checking only are left out."));
    if (explained) {
      section("Why " + explained);
      list(wayFrom(explained, impact).map(i => ({ ...i, names: [i.source, "→ " + i.target], go: i.source, note: note(i) })));
    }
    groups.forEach((names, index) => {
      const group = element("details"), summary = element("summary");
      summary.appendChild(heading(!index ? "Import it directly" : "Through " + plural(index, "other module"), names.length, "near-" + Math.min(index + 1, 3)));
      group.appendChild(summary);
      // Fill long lists only when they are opened.
      const fillIt = () => { if (group.open && group.children.length === 1) list(names.sort().map(n => ({ names: [n], go: n })), "", group); };
      group.open = opened.has(index) ? opened.get(index) : !index;
      fillIt();
      group.addEventListener("toggle", () => { opened.set(index, group.open); fillIt(); });
      details.appendChild(group);
    });
  }

  // --- The diagram
  // The first view: the packages with the most imports between them, each one
  // above what it imports. Opening a package or a module shows its neighbors.
  const diagram = $("diagram");
  let view = "map", currentGroup = null, link = null, spreadOut = {};
  // With many packages, the ones that share the start of their name are one box.
  const groups = (function () {
    if (!boxes.length) return tiles.map(t => ({ title: t.label, tiles: [t], module: t }));
    const plain = areas.map(area => ({ title: area.title, tiles: area.tiles, areas: [area] }));
    if (areas.length <= 12) return plain;
    const start = area => { const parts = area.title.split(/(?<=[_.])/); return parts.length > 2 ? parts[0] + parts[1] : area.title; };
    const merged = new Map();
    areas.forEach(area => { const key = start(area); if (!merged.has(key)) merged.set(key, []); merged.get(key).push(area); });
    const joined = [];
    merged.forEach((list, key) => {
      if (list.length < 3) list.forEach(area => joined.push(plain[area.index]));
      else joined.push({ title: key + "*", tiles: list.flatMap(area => area.tiles), areas: list });
    });
    return joined.length < 5 ? plain : joined;
  })();
  groups.forEach((group, index) => { group.index = index; group.tiles.forEach(t => { t.group = group; }); });
  // The imports between each two groups: `count` of them, `running` without the
  // ones for type checking only.
  const links = new Map();
  imports.forEach(i => {
    const from = byName.get(i.source).group, to = byName.get(i.target).group;
    if (from === to) return;
    const key = from.index + ">" + to.index;
    if (!links.has(key)) links.set(key, { from, to, count: 0, running: 0, bad: false, imports: [] });
    const l = links.get(key);
    l.count++; l.imports.push(i);
    if (!i.typing) l.running++;
    if (i.violation) l.bad = true;
  });
  const allLinks = Array.from(links.values()).sort((a, b) => b.count - a.count);
  groups.forEach(group => {
    group.into = allLinks.filter(l => l.to === group);
    group.out = allLinks.filter(l => l.from === group);
    group.size = group.into.concat(group.out).reduce((sum, l) => sum + l.count, 0);
  });
  // Pairs of packages that import each other, the ones with the fewest imports to remove first.
  const pairs = !boxes.length ? [] : allLinks.filter(l => l.running).map(l => ({ few: l, many: links.get(l.to.index + ">" + l.from.index) }))
    .filter(({ few, many }) => many && many.running && (few.running < many.running || few.running === many.running && few.from.index < few.to.index))
    .sort((a, b) => a.few.running - b.few.running || b.many.running - a.many.running);

  // Chooses what the diagram shows, and gives every box a rank.
  function plan() {
    const most = 10, arrows = 14, ranks = Math.max(3, Math.min(5, Math.floor(free().h / 120)));
    const linked = groups.filter(group => group.size).sort((a, b) => b.size - a.size);
    const needed = new Set(allLinks.filter(l => l.bad).slice(0, 6).flatMap(l => [l.from, l.to]));
    const shown = new Set(linked.filter((group, index) => index < most && boxes.length || needed.has(group)));
    // Single modules: the most connected one, then the ones that go with it.
    if (!boxes.length && linked.length) {
      shown.add(linked[0]);
      while (shown.size < most) {
        const next = allLinks.filter(l => shown.has(l.from) !== shown.has(l.to)).map(l => shown.has(l.from) ? l.to : l.from).sort((a, b) => b.size - a.size)[0];
        if (!next) break;
        shown.add(next);
      }
    }
    const nodes = groups.filter(group => shown.has(group)), between = allLinks.filter(l => shown.has(l.from) && shown.has(l.to));
    // The order with the fewest imports that go up.
    let order = nodes.slice();
    const weight = (a, b) => { const l = links.get(a.index + ">" + b.index); return l ? l.running + (l.count - l.running) * 0.1 : 0; };
    for (let again = true, turns = 0; again && turns < 20; turns++) {
      again = false;
      order.slice().forEach(node => {
        const at = order.indexOf(node), rest = order.filter(other => other !== node);
        let cost = rest.reduce((sum, other) => sum + weight(other, node), 0), best = 0, least = cost;
        const costs = [cost];
        rest.forEach((other, i) => { cost += weight(node, other) - weight(other, node); costs.push(cost); });
        // Above everything, what imports it goes up. Each step down turns one pair around.
        costs.forEach((value, i) => { if (value < least - 1e-6) { least = value; best = i; } });
        if (costs[at] > least + 1e-6) { rest.splice(best, 0, node); order = rest; again = true; }
      });
    }
    const place = new Map(order.map((node, i) => [node, i]));
    const up = l => place.get(l.from) > place.get(l.to);
    const edge = l => up(l) ? { l, a: l.to, b: l.from, up: true } : { l, a: l.from, b: l.to, up: false };
    const rankBy = edges => {
      const rank = new Map(order.map(node => [node, 0]));
      order.forEach(node => edges.forEach(e => { if (e.a === node) rank.set(e.b, Math.max(rank.get(e.b), rank.get(node) + 1)); }));
      return rank;
    };
    const chosen = [], has = l => chosen.some(e => e.l === l);
    const add = (l, forced) => {
      if (has(l)) return;
      chosen.push(edge(l));
      if (!forced && Math.max(...rankBy(chosen).values()) >= ranks) chosen.pop();
    };
    between.filter(l => l.bad).slice(0, 6).forEach(l => add(l, true));
    const down = between.filter(l => !up(l));
    nodes.forEach(node => { const own = down.find(l => l.from === node || l.to === node); if (own) add(own); });
    down.forEach(l => { if (chosen.length < arrows - 1) add(l); });
    // The strongest import that closes a cycle.
    const leads = (from, to) => { const seen = new Set([from]), queue = [from]; for (const n of queue) n.out.forEach(l => { if (l.running && !seen.has(l.to)) { seen.add(l.to); queue.push(l.to); } }); return seen.has(to); };
    // With few connections, none is left out.
    if (between.length <= arrows) between.forEach(l => add(l, true));
    const back = between.find(l => up(l) && l.running && leads(l.to, l.from));
    if (back) add(back);
    chosen.forEach(e => { e.cycle = e.up && e.l.running && leads(e.l.to, e.l.from); });
    // A box that lost all its arrows goes with the others below.
    const kept = order.filter(node => chosen.some(e => e.a === node || e.b === node));
    return { nodes: kept, rest: groups.filter(group => !kept.includes(group)), edges: chosen, rank: rankBy(chosen), connections: allLinks.length };
  }

  // Ranked rows, with room kept in every row for the arrows that pass through it.
  function layout({ nodes, edges, rank }, room) {
    const high = 56, rows = [];
    const put = (r, item) => { (rows[r] = rows[r] || []).push(item); return item; };
    const items = new Map(nodes.map(node => [node, put(rank.get(node), { node, w: 0, up: [], down: [] })]));
    const pieces = [];
    edges.forEach(e => {
      let from = items.get(e.a);
      e.pieces = [];
      const connect = to => { const piece = { e, from, to }; from.down.push(piece); to.up.push(piece); pieces.push(piece); e.pieces.push(piece); from = to; };
      for (let r = rank.get(e.a) + 1; r < rank.get(e.b); r++) connect(put(r, { w: 12, up: [], down: [] }));
      connect(items.get(e.b));
    });
    items.forEach((item, node) => { item.w = Math.ceil(Math.max(128, Math.min(260, width(node.title) * 15 + 34), node.module ? 0 : width(plural(node.tiles.length, "module")) * 12 + 84, (Math.max(item.up.length, item.down.length) + 1) * 14) / 4) * 4; });
    // Order each row by where its neighbors are, and keep the best try.
    const index = () => rows.forEach(row => row.forEach((item, i) => { item.i = i; }));
    const crossings = () => {
      let sum = 0;
      rows.forEach(row => {
        const own = row.flatMap(item => item.down);
        own.forEach((p, i) => own.slice(i + 1).forEach(q => { if ((p.from.i - q.from.i) * (p.to.i - q.to.i) < 0) sum++; }));
      });
      return sum;
    };
    index();
    let best = rows.map(row => row.slice()), least = crossings();
    const mean = list => list.reduce((a, b) => a + b, 0) / list.length;
    for (let turn = 0; turn < 24 && least; turn++) {
      (turn % 2 ? rows.slice().reverse() : rows).forEach(row => {
        row.forEach(item => { const near = turn % 2 ? item.down.map(p => p.to.i) : item.up.map(p => p.from.i); item.key = near.length ? mean(near) : item.i; });
        row.sort((a, b) => a.key - b.key || a.i - b.i);
        index();
      });
      if (crossings() < least) { least = crossings(); best = rows.map(row => row.slice()); }
    }
    best.forEach((row, r) => { rows[r] = row; });
    index();
    // Move each item toward its neighbors, without changing the order of its row.
    const space = (a, b) => (a.w + b.w) / 2 + (a.node && b.node ? 36 : 20);
    const spread = (row, wish) => {
      const offsets = [0];
      row.forEach((item, i) => { if (i) offsets.push(offsets[i - 1] + space(row[i - 1], item)); });
      const blocks = [];
      row.forEach((item, i) => {
        blocks.push({ sum: wish(item) - offsets[i], n: 1 });
        while (blocks.length > 1 && blocks[blocks.length - 2].sum / blocks[blocks.length - 2].n > blocks[blocks.length - 1].sum / blocks[blocks.length - 1].n) {
          const last = blocks.pop(); blocks[blocks.length - 1].sum += last.sum; blocks[blocks.length - 1].n += last.n;
        }
      });
      let i = 0;
      blocks.forEach(block => { for (let n = 0; n < block.n; n++, i++) row[i].x = block.sum / block.n + offsets[i]; });
    };
    rows.forEach(row => spread(row, () => 0));
    for (let turn = 0; turn < 30; turn++) (turn % 2 ? rows.slice().reverse() : rows).forEach(row => spread(row, item => {
      const near = item.up.map(p => p.from.x).concat(item.down.map(p => p.to.x));
      return near.length ? mean(near) : item.x;
    }));
    const left = Math.min(...rows.flat().map(item => item.x - item.w / 2));
    rows.flat().forEach(item => { item.x = Math.round(item.x - left); });
    const wide = Math.max(...rows.flat().map(item => item.x + item.w / 2));
    // Every arrow has its own place on the edge of a box.
    rows.flat().forEach(item => {
      const share = (list, key, other) => list.sort((a, b) => a[other].x - b[other].x).forEach((p, i) => { p[key] = item.node ? item.x - item.w / 2 + item.w * (i + 1) / (list.length + 1) : item.x; });
      share(item.down, "x1", "to"); share(item.up, "x2", "from");
    });
    // Between two rows, arrows turn on lines of their own.
    const gutters = rows.slice(0, -1).map(row => {
      const own = row.flatMap(item => item.down);
      own.forEach(p => {
        if (Math.abs(p.x1 - p.x2) < 14 && p.to.node && p.to.up.every(q => q === p || Math.abs(q.x2 - p.x1) > 9) && Math.abs(p.x1 - p.to.x) < p.to.w / 2 - 8) p.x2 = p.x1;
        // Two arrows must not run down the same line.
        for (let n = 0; n < 6 && own.some(q => q !== p && Math.abs(q.x1 - p.x2) < 7 && p.x1 !== p.x2); n++) if (p.to.node) p.x2 += 7;
      });
      const bent = own.filter(p => Math.abs(p.x1 - p.x2) >= 1);
      bent.sort((a, b) => (a.x2 > a.x1 ? -1 : 1) * a.x1 - (b.x2 > b.x1 ? -1 : 1) * b.x1);
      const inside = (x, p) => x > Math.min(p.x1, p.x2) - 1 && x < Math.max(p.x1, p.x2) + 1;
      const cost = (a, b) => (inside(a.x2, b) ? 1 : 0) + (inside(b.x1, a) ? 1 : 0) + (Math.abs(a.x2 - b.x1) < 6 ? 20 : 0);
      for (let again = true, n = 0; again && n < 40; n++) {
        again = false;
        for (let i = 1; i < bent.length; i++) if (cost(bent[i], bent[i - 1]) < cost(bent[i - 1], bent[i])) { [bent[i - 1], bent[i]] = [bent[i], bent[i - 1]]; again = true; }
      }
      bent.forEach((p, i) => { p.line = 0; bent.slice(0, i).forEach(q => { if (Math.max(Math.min(p.x1, p.x2), Math.min(q.x1, q.x2)) < Math.min(Math.max(p.x1, p.x2), Math.max(q.x1, q.x2)) + 12) p.line = Math.max(p.line, q.line + 1); }); });
      return { own, lines: bent.length ? Math.max(...bent.map(p => p.line)) + 1 : 0 };
    });
    const least_gap = gutters.map(g => 40 + g.lines * 12), used = rows.length * high + least_gap.reduce((a, b) => a + b, 0);
    const extra = Math.max(0, Math.min(44, (room.h - used) / Math.max(1, gutters.length)));
    let y = 0;
    rows.forEach((row, r) => {
      row.forEach(item => { item.y = y; });
      const gutter = gutters[r];
      if (!gutter) return;
      const gap = least_gap[r] + extra, from = y + high;
      gutter.own.forEach(p => { p.y1 = from; p.y2 = from + gap; p.turn = from + (gap - 6) / 2 + ((p.line || 0) - (gutter.lines - 1) / 2) * 12; });
      y = from + gap;
    });
    edges.forEach(e => {
      e.points = [];
      e.pieces.forEach((p, i) => {
        e.points.push([p.x1, i ? p.y1 - high : p.y1], [p.x1, p.turn], [p.x2, p.turn], [p.x2, p.y2]);
      });
      if (e.up) e.points.reverse();
    });
    return { items: Array.from(items.values()), w: wide, h: y + high, high };
  }
  // An arrow along right angles with round corners, and its head.
  function arrowPath(points, kind, data = "", size = 0) {
    const way = points.filter((p, i) => !i || Math.hypot(p[0] - points[i - 1][0], p[1] - points[i - 1][1]) > 0.5)
      .filter((p, i, list) => !i || i === list.length - 1 || !(Math.abs(list[i - 1][0] - list[i + 1][0]) < 0.5 || Math.abs(list[i - 1][1] - list[i + 1][1]) < 0.5));
    let d = "M" + way[0].map(n => n.toFixed(1));
    way.slice(1, -1).forEach((p, i) => {
      const to = (q) => { const length = Math.hypot(q[0] - p[0], q[1] - p[1]), r = Math.min(8, length / 2); return [p[0] + (q[0] - p[0]) * r / length, p[1] + (q[1] - p[1]) * r / length].map(n => n.toFixed(1)); };
      d += " L" + to(way[i]) + " Q" + p.map(n => n.toFixed(1)) + " " + to(way[i + 2]);
    });
    const end = way[way.length - 1], before = way[way.length - 2] || end, length = Math.hypot(end[0] - before[0], end[1] - before[1]) || 1;
    const ux = (end[0] - before[0]) / length, uy = (end[1] - before[1]) / length, x = end[0] - ux, y = end[1] - uy;
    d += " L" + [x - ux * 5, y - uy * 5].map(n => n.toFixed(1));
    const head = [[x, y], [x - ux * 9 - uy * 4.5, y - uy * 9 + ux * 4.5], [x - ux * 9 + uy * 4.5, y - uy * 9 - ux * 4.5]].map(p => p.map(n => n.toFixed(1)).join()).join(" ");
    return '<g class="' + kind + '" ' + data + '><path class="halo" d="' + d + '"/><path class="line" d="' + d + '"' + (size ? ' style="stroke-width:' + size + '"' : "") + '/><polygon points="' + head + '"/></g>';
  }
  function drawing(w, h, content) {
    const holder = element("div", "", "lines");
    holder.setAttribute("aria-hidden", "true");
    holder.innerHTML = '<svg width="' + Math.ceil(w) + '" height="' + Math.ceil(h) + '">' + content + "</svg>";
    return holder;
  }
  function press(className, parts, action) {
    const button = element("button", "", className);
    button.type = "button";
    button.append(...parts);
    button.addEventListener("click", () => { action(); const here = diagram.querySelector("[aria-current]"); if (here) here.focus({ preventScroll: true }); });
    return button;
  }
  function openGroup(group) {
    if (group && group.module) { select(group.module.name); return; }
    currentGroup = group; link = null; spreadOut = {};
    select(null);
  }
  function openLink(l) { currentGroup = l.from; link = l; select(null); }

  function showDiagram() {
    if (view !== "diagram") return;
    const room = free();
    Object.assign(diagram.style, { left: room.x + "px", top: room.y + "px", width: room.w + "px", height: room.h + "px" });
    diagram.replaceChildren();
    diagram.scrollTop = diagram.scrollLeft = 0;
    const way = element("nav", "", "crumbs");
    way.setAttribute("aria-label", "Where you are");
    const steps = [[boxes.length ? "All packages" : "All modules", () => openGroup(null)]];
    if (currentGroup && !currentGroup.module) steps.push([currentGroup.title, () => openGroup(currentGroup)]);
    if (selected) steps.push([currentGroup && selected === currentGroup.title ? byName.get(selected).label : selected, () => { if (impact) showImpact(false); }]);
    if (impact) steps.push([explained ? "Why " + explained : "Impact", () => {}]);
    steps.forEach(([text, action], i) => {
      const last = i === steps.length - 1, step = last ? element("span", text) : press("", [text], action);
      if (last) { step.setAttribute("aria-current", "page"); step.tabIndex = -1; }
      way.append(step);
    });
    diagram.append(way);
    $("note").replaceChildren();
    const space = { w: room.w, h: room.h - 44 };
    if (explained) drawWay(); else if (impact) drawImpact(space); else if (selected) drawModule(space); else if (currentGroup) drawGroup(space); else drawPackages(space);
  }
  function say(...parts) { $("note").append(...parts); }
  function sample(kind, text) {
    const item = element("span", "", "sample");
    item.innerHTML = '<svg viewBox="0 0 28 10" aria-hidden="true"><g class="' + kind + '"><path class="line" d="M0,5 H22"/><polygon points="28,5 20,1 20,9"/></g></svg>';
    item.append(text);
    return item;
  }

  function drawPackages(room) {
    const p = plan(), chips = p.rest.length ? element("div", "", "rest") : null, word = boxes.length ? "package" : "module";
    if (chips) {
      chips.append(element("h3", (p.nodes.length ? "+" + plural(p.rest.length, "more " + word) : plural(p.rest.length, word)) + (p.nodes.length ? " not drawn here" : "")));
      const rest = p.rest.slice().sort((a, b) => b.size - a.size || b.tiles.length - a.tiles.length), most = 60;
      rest.slice(0, most).forEach(group => chips.append(press("chip", [element("b", group.title), group.module ? "" : element("small", number(group.tiles.length))], () => openGroup(group))));
      if (rest.length > most) chips.append(element("small", "and " + number(rest.length - most) + " more. Search for them, or see all modules."));
    }
    if (!p.nodes.length) { diagram.append(chips); return; }
    const plane = element("div", "", "plane"), area = element("div", "", "area");
    diagram.append(area);
    area.append(plane);
    if (chips) diagram.append(chips);
    const l = layout(p, { w: room.w, h: room.h - (chips ? Math.min(chips.offsetHeight, 110) : 0) - 24 });
    Object.assign(plane.style, { width: l.w + "px", height: l.h + "px" });
    const most = Math.max(...p.edges.map(e => e.l.count));
    const lines = p.edges.map(e => arrowPath(e.points, e.l.bad ? "bad" : e.cycle ? "cycle" : e.l.running ? "plain" : "plain typing", 'data-from="' + e.l.from.index + '" data-to="' + e.l.to.index + '"', (1.2 + 2.3 * Math.sqrt(e.l.count / most)).toFixed(1)));
    plane.append(drawing(l.w, l.h, lines.join("")));
    const labels = p.edges.map(e => {
      // On its longest straight part.
      let best = [[0, 0], [0, 0]], long = -1;
      e.points.forEach((q, i) => { if (!i) return; const o = e.points[i - 1], n = Math.hypot(q[0] - o[0], q[1] - o[1]); if (n > long) { long = n; best = [o, q]; } });
      const label = element("span", number(e.l.count), "count");
      Object.assign(label.style, { left: (best[0][0] + best[1][0]) / 2 + "px", top: (best[0][1] + best[1][1]) / 2 + "px" });
      plane.append(label);
      return label;
    });
    const near = group => {
      plane.classList.toggle("near", !!group);
      p.edges.forEach((e, i) => {
        const own = group && (e.l.from === group || e.l.to === group);
        plane.querySelectorAll("g")[i].classList.toggle("own", !!own);
        labels[i].classList.toggle("own", !!own);
      });
      l.items.forEach(item => item.button.classList.toggle("own", !group || item.node === group || p.edges.some(e => (e.l.from === group && e.l.to === item.node) || (e.l.to === group && e.l.from === item.node))));
    };
    l.items.sort((a, b) => a.y - b.y || a.x - b.x).forEach(item => {
      const group = item.node, users = group.into.length;
      const button = item.button = press("box own", [element("b", group.title), element("small", group.module ? "used by " + number(group.module.importers) : plural(group.tiles.length, "module"))], () => openGroup(group));
      button.title = group.title + "\nImported by " + plural(users, word) + ", imports " + number(group.out.length);
      if (boxes.length && users) button.append(element("i", number(users) + " in"));
      button.dataset.group = group.index;
      Object.assign(button.style, { left: item.x - item.w / 2 + "px", top: item.y + "px", width: item.w + "px", height: l.high + "px" });
      ["pointerenter", "focus"].forEach(type => button.addEventListener(type, () => near(group)));
      ["pointerleave", "blur"].forEach(type => button.addEventListener(type, () => near(null)));
      plane.append(button);
    });
    const hidden = p.connections - p.edges.length;
    say(sample("plain", "imports" + (boxes.length ? ", thicker for more" : "")));
    if (p.edges.some(e => e.cycle && !e.l.bad)) say(sample("cycle", "goes back up: a cycle"));
    if (p.edges.some(e => !e.l.running && !e.l.bad)) say(sample("plain typing", "type checking only"));
    if (p.edges.some(e => e.l.bad)) say(sample("bad", "breaks a rule"));
    if (boxes.length) say(element("span", "“3 in”: 3 packages import it"));
    if (hidden) say(element("span", number(p.edges.length) + " of " + number(p.connections) + " connections are drawn. Click a " + word + " to see all of its own."));
  }

  // A column of modules. When they are too many to read, they become packages with a count.
  function column(title, tone, key, entries, most, action) {
    const box = element("section", "", "column " + tone), rows = [];
    const head = element("h3", title + " ");
    head.append(element("span", number(entries.length)));
    box.append(head);
    const add = (parts, entry, act, extra = "") => { const row = act ? press("row " + extra, parts, act) : element("div", "", "row " + extra); if (!act) row.append(...parts); box.append(row); rows.push({ row, entry }); };
    const name = entry => { const b = element("b"); breakable(b, entry.name); return b; };
    const open = spreadOut[key], packages = new Map();
    entries.forEach(entry => { const area = areas[byName.get(entry.name).index]; if (!packages.has(area)) packages.set(area, []); packages.get(area).push(entry); });
    let list = entries;
    if (open) {
      list = packages.get(open) || [];
      box.append(press("back", ["‹ All packages"], () => { spreadOut[key] = null; describe(); }));
    }
    if (open || list.length <= most || !boxes.length || packages.size < 2) {
      const shown = list.length <= most ? list : list.slice(0, most - 1);
      shown.forEach(entry => add([name(entry)].concat(entry.violation ? element("em", "Breaks a rule") : []), entry, () => action(entry.name)));
      if (shown.length < list.length) add([element("small", "+" + number(list.length - shown.length) + " more in the list")], {}, null, "more");
    } else {
      const sortedPackages = Array.from(packages).sort((a, b) => b[1].length - a[1].length), shown = sortedPackages.length <= most ? sortedPackages : sortedPackages.slice(0, most - 1), top = sortedPackages[0][1].length;
      shown.forEach(([area, own]) => {
        add([element("b", area.title), element("small", number(own.length))], { violation: own.some(e => e.violation), typing: own.every(e => e.typing) }, () => { spreadOut[key] = area; describe(); }, "package-row");
        rows[rows.length - 1].row.style.setProperty("--share", own.length / top * 100 + "%");
      });
      const left = sortedPackages.slice(shown.length);
      if (left.length) add([element("small", "+" + plural(left.length, "more package") + ", " + plural(left.reduce((sum, [, own]) => sum + own.length, 0), "module"))], {}, null, "more");
    }
    if (!entries.length) box.append(element("p", "None"));
    return { box, rows };
  }
  // Arrows between the rows of a column and the box in the middle, nested so that none cross.
  function connect(plane, middle, left, right) {
    if (narrow.matches) return;
    const base = plane.getBoundingClientRect(), at = node => { const r = node.getBoundingClientRect(); return { x: r.left - base.left, y: r.top - base.top, w: r.width, h: r.height }; };
    const center = at(middle), out = [];
    [[left, 1], [right, -1]].forEach(([rows, side]) => {
      const own = rows.filter(({ entry }) => entry).map(({ row, entry }) => ({ box: at(row), entry }));
      own.forEach((o, i) => { o.y = o.box.y + o.box.h / 2; o.port = center.y + center.h * (i + 1) / (own.length + 1); });
      // Straight where a small move of the port allows it.
      own.forEach((o, i) => { if (o.y > center.y + 8 && o.y < center.y + center.h - 8 && Math.abs(o.y - o.port) < 24 && [own[i - 1], own[i + 1]].every(n => !n || Math.abs(n.port - o.y) > 9 && (n.port < o.y) === (n.y < o.y))) o.port = o.y; });
      const down = own.filter(o => o.y < o.port), up = own.filter(o => o.y >= o.port).reverse();
      [down, up].forEach(list => list.forEach((o, i) => { o.lane = i; }));
      own.forEach(o => {
        const edge = side > 0 ? center.x : center.x + center.w, start = side > 0 ? o.box.x + o.box.w : o.box.x, gap = Math.abs(edge - start);
        const lane = edge - side * (18 + o.lane * Math.min(9, (gap - 40) / own.length)), points = [[start, o.y], [lane, o.y], [lane, o.port], [edge, o.port]];
        if (side < 0) points.reverse();
        out.push(arrowPath(points, (o.entry.violation ? "bad" : side > 0 ? "in" : "out") + (o.entry.typing ? " typing" : ""), "", 1.5));
      });
    });
    plane.prepend(drawing(base.width, base.height, out.join("")));
  }
  function three(left, middle, right) {
    const plane = element("div", "", "plane three");
    plane.append(left.box, middle, right.box);
    middle.style.minHeight = Math.max(left.rows.length, right.rows.length) * 12 + 24 + "px";
    diagram.append(plane);
    connect(plane, middle, left.rows, right.rows);
  }
  function drawModule(room) {
    const t = byName.get(selected), most = narrow.matches ? 8 : Math.max(4, Math.floor((room.h - 70) / 44));
    const ends = (key, other) => imports.filter(i => i[key] === selected).map(i => ({ name: i[other], violation: i.violation, typing: i.typing }))
      .sort((a, b) => b.violation - a.violation || byName.get(b.name).importers - byName.get(a.name).importers || (a.name < b.name ? -1 : 1));
    const middle = element("div", "", "center");
    middle.append(breakable(element("b"), t.label), element("small", t.group.module ? "" : areas[t.index].title));
    const into = ends("target", "source"), out = ends("source", "target");
    three(column("Imported by", "in", "in", into, most, select), middle, column("Imports", "out", "out", out, most, select));
    if (into.length) say(sample("in", "imports it"));
    if (out.length) say(sample("out", "it imports"));
    if (into.concat(out).some(e => e.typing)) say(sample("plain typing", "type checking only"));
    if (into.concat(out).some(e => e.violation)) say(sample("bad", "breaks a rule"));
  }
  function drawGroup(room) {
    const group = currentGroup, most = narrow.matches ? 8 : Math.max(4, Math.floor((room.h - 70) / 44));
    const side = (title, tone, list, other) => {
      const box = element("section", "", "column " + tone), head = element("h3", title + " "), rows = [], shown = list.length <= most ? list : list.slice(0, most - 1);
      head.append(element("span", plural(list.length, "package")));
      box.append(head);
      shown.forEach(l => {
        const row = press("row package-row", [element("b", l[other].title), element("small", number(l.count))], () => openLink(l));
        row.title = plural(l.count, "import");
        if (link === l) row.setAttribute("aria-pressed", "true");
        row.style.setProperty("--share", l.count / list[0].count * 100 + "%");
        box.append(row);
        rows.push({ row, entry: { violation: l.bad } });
      });
      if (shown.length < list.length) { const more = element("div", "", "row more"); more.append(element("small", "+" + plural(list.length - shown.length, "more package") + ", " + plural(list.slice(shown.length).reduce((sum, l) => sum + l.count, 0), "import"))); box.append(more); rows.push({ row: more, entry: {} }); }
      if (!list.length) box.append(element("p", "None"));
      return { box, rows };
    };
    const middle = element("div", "", "center package-center");
    middle.append(element("b", group.title), element("small", plural(group.tiles.length, "module") + (group.areas.length > 1 ? " in " + plural(group.areas.length, "package") : "")));
    const inside = group.tiles.slice().sort((a, b) => b.importers - a.importers || (a.name < b.name ? -1 : 1)), few = inside.slice(0, Math.max(3, Math.min(8, Math.floor((room.h - 190) / 36))));
    few.forEach(t => middle.append(press("inside", [element("b", t.label), element("small", number(t.importers))], () => select(t.name))));
    const all_of_them = press("inside all", [inside.length > few.length ? "See all " + number(inside.length) + " modules" : "See them on the map"], () => { setView("map"); if (group.areas.length === 1) flyTo(group.areas[0]); });
    middle.append(all_of_them);
    three(side("Imported by", "in", group.into, "from"), middle, side("Imports", "out", group.out, "to"));
    say(sample("in", "imports it"), sample("out", "it imports"), element("span", "Numbers in the columns count imports. Inside the package, they count the modules that import each one."));
  }
  function drawImpact(room) {
    const most = narrow.matches ? 8 : Math.max(4, Math.floor((room.h - 70) / 44)), steps = [[], [], []];
    impact.forEach(({ steps: n }, name) => steps[Math.min(n, 3) - 1].push({ name }));
    const plane = element("div", "", "plane steps"), middle = element("div", "", "center");
    middle.append(element("small", "If you change"), breakable(element("b"), selected));
    plane.append(middle);
    ["Import it directly", "Through 1 other module", "Through 2 or more"].forEach((title, i) => {
      if (steps[i].length) plane.append(column(title, "near-" + (i + 1), "step" + i, steps[i].sort((a, b) => a.name < b.name ? -1 : 1), most, explain).box);
    });
    diagram.append(plane);
    say(element("span", "These modules could be affected. Open a package and click a module to see why."));
  }
  // The chain of imports that connects an affected module to the changed one.
  function drawWay() {
    const plane = element("div", "", "plane chain"), steps = wayFrom(explained, impact);
    const box = (name, last) => { const node = element("div", "", "center" + (last ? "" : " light")); node.append(breakable(element("b"), name)); return node; };
    plane.append(box(explained));
    say(sample("in", "imports"));
    steps.forEach((i, n) => {
      const arrow = element("div", "", "down");
      arrow.innerHTML = '<svg width="20" height="44" aria-hidden="true">' + arrowPath([[10, 0], [10, 44]], i.violation ? "bad" : "in", "", 1.8) + "</svg>";
      arrow.append(element("span", "imports, " + (i.places[0] || "")));
      plane.append(arrow, box(i.target, n === steps.length - 1));
    });
    diagram.append(plane);
  }
  function setView(name) {
    view = tiles.length ? name : "map";
    document.body.dataset.view = view;
    diagram.hidden = view !== "diagram";
    $("map").hidden = view !== "map" && tiles.length > 0;
    ["diagram", "map"].forEach(key => $("view-" + key).setAttribute("aria-pressed", String(key === view)));
    if (selected) currentGroup = byName.get(selected).group;
    describe();
    if (tiles.length) resize();
  }
  $("view-diagram").addEventListener("click", () => setView("diagram"));
  $("view-map").addEventListener("click", () => setView("map"));

  // --- Search
  let listed = [];
  function closeResults() {
    results.hidden = true;
    search.setAttribute("aria-expanded", "false");
    search.removeAttribute("aria-activedescendant");
  }
  // The matches, or the most imported modules before anything is typed.
  function openResults() {
    const query = search.value.trim();
    listed = query ? matches.slice(0, 100) : popular;
    const options = element("div");
    options.setAttribute("role", "listbox");
    options.setAttribute("aria-label", query ? "Matching modules" : "Most imported");
    listed.forEach((t, index) => {
      const option = options.appendChild(element("div"));
      option.id = "result-" + index;
      option.setAttribute("role", "option");
      option.append(breakable(element("span"), t.name), element("small", "used by " + number(t.importers)));
      option.addEventListener("pointerdown", ev => ev.preventDefault());
      option.addEventListener("click", () => goTo(index));
    });
    results.replaceChildren(element("p", !query ? "Most imported" : !matches.length ? "No module has this in its name." :
      matches.length > 100 ? "The first 100 of " + number(matches.length) + " matches" : plural(matches.length, "match").replace("matchs", "matches")), options);
    results.hidden = !query && !popular.length;
    search.setAttribute("aria-expanded", String(!results.hidden));
    mark();
  }
  function mark() {
    Array.from(results.querySelectorAll("[role=option]")).forEach((option, index) => {
      option.setAttribute("aria-selected", String(index === current));
      if (index === current) option.scrollIntoView({ block: "nearest" });
    });
    if (current >= 0) search.setAttribute("aria-activedescendant", "result-" + current); else search.removeAttribute("aria-activedescendant");
  }
  function goTo(index) {
    current = index;
    const from = search.value.trim() ? matches : popular;
    select(from[index].name);
    if (from === matches) found.textContent = number(index + 1) + " of " + number(matches.length);
    // Screen readers also hear which module that is.
    found.appendChild(element("span", " " + selected, "spoken"));
    closeResults();
  }
  function findMatches() {
    const query = search.value.trim().toLowerCase();
    matches = query ? sorted.filter(t => t.name.toLowerCase().includes(query)) : [];
    current = -1;
    found.textContent = !query ? "" : matches.length === 1 ? "1 match" : (matches.length ? number(matches.length) : "No") + " matches";
    select(null);
  }
  search.addEventListener("input", () => { findMatches(); openResults(); });
  search.addEventListener("focus", openResults);
  search.addEventListener("click", () => { if (results.hidden) openResults(); });
  search.addEventListener("blur", closeResults);
  search.addEventListener("keydown", ev => {
    if (ev.isComposing) return;
    const step = ev.key === "ArrowDown" ? 1 : ev.key === "ArrowUp" ? -1 : 0;
    if (step) {
      ev.preventDefault();
      if (results.hidden) openResults();
      if (listed.length) { current = current < 0 && step < 0 ? listed.length - 1 : (current + step + listed.length) % listed.length; mark(); }
    } else if (ev.key === "Enter") {
      ev.preventDefault();
      const from = search.value.trim() ? matches : popular;
      if (!from.length) return;
      // Enter takes the marked result. Once the list is closed, it goes on to the next match.
      if (!results.hidden) goTo(Math.max(current, 0));
      else goTo((current + (ev.shiftKey ? -1 : 1) + from.length) % from.length);
    }
  });

  // --- Controls
  all.addEventListener("change", () => { if (selected) select(null); refresh(); });
  $("in").addEventListener("click", () => zoomBy(1.6));
  $("out").addEventListener("click", () => zoomBy(1 / 1.6));
  $("reset").addEventListener("click", () => {
    search.value = "";
    all.checked = showAllAtFirst;
    dismissed = false;
    findMatches();
    goHome();
  });
  const dark = matchMedia("(prefers-color-scheme: dark)");
  function setTheme(name) {
    root.dataset.theme = name;
    readColors();
    tiles.forEach(t => { t.color = null; });
    paint();
  }
  $("theme").addEventListener("click", () => setTheme(colors.dark ? "light" : "dark"));
  dark.addEventListener("change", () => setTheme(dark.matches ? "dark" : "light"));
  window.addEventListener("keydown", ev => {
    if (ev.key === "Escape") {
      hideTip();
      if (!results.hidden) closeResults();
      else if (explained) explain(null); else if (impact) showImpact(false); else if (selected) select(null);
      else if (view === "diagram") { if (link) openGroup(currentGroup); else if (currentGroup) openGroup(null); }
      else if (!atHome) goHome();
    }
    if (ev.target === search || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === "/") { ev.preventDefault(); search.focus(); search.select(); }
    if (view !== "map") return;
    if (ev.key === "+" || ev.key === "=") zoomBy(1.6);
    if (ev.key === "-") zoomBy(1 / 1.6);
    if (ev.key === "0") goHome();
  });
  function resize() {
    const ratio = devicePixelRatio || 1;
    stage.width = Math.round(innerWidth * ratio);
    stage.height = Math.round(innerHeight * ratio);
    settle();
    arrange();
    atHome = true;
    camera = home();
    refresh();
    showDiagram();
  }
  $("grouped").textContent = areas.length > hues.length ? "" : boxes.length ? " Each color is a package." : " Each color is a level of imports.";
  setTheme(dark.matches ? "dark" : "light");
  if (!tiles.length) setView("map");
  // A phone has no room for the diagram, so it starts with the map.
  if (tiles.length) { setView(narrow.matches ? "map" : "diagram"); window.addEventListener("resize", resize); }
})();
</script>
</body>
</html>
"""


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def format_html(graph: nx.DiGraph, *, title: str = "Import graph") -> str:
    """Return a single HTML page that maps the graph. It loads nothing from the network."""
    crowded = graph.number_of_edges() >= _CROWDED_EDGES
    violations = sum(1 for _, _, data in graph.edges(data=True) if data.get("violation"))
    stats = html.escape(
        f"{_plural(graph.number_of_nodes(), 'module')}, "
        f"{_plural(graph.number_of_edges(), 'import')}"
    )
    if violations:
        stats += f", <strong>{_plural(violations, 'import')} breaking rules</strong>"
    replacements = {
        "__TITLE__": html.escape(title),
        "__STATS__": stats,
        "__BAD__": _VIOLATION_COLOR,
        "__ALL__": "" if crowded else "checked",
        "__CROWDED__": str(_CROWDED_EDGES),
        "__MAP__": _map_html(graph),
        "__LEGEND__": _legend(graph),
        "__IMPORTS__": _import_data(graph),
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

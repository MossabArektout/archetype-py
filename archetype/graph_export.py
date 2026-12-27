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
                f'<section class="package">\n<h2>{html.escape(name or "Top level")}</h2>\n'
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
  /* --out and --in are what a module imports and what imports it: told apart
     from each other and from --bad with color blindness too. */
  :root { color-scheme: light dark; --fg: #1f2328; --muted: #59636e; --bg: #ffffff; --panel: #f6f8fa; --dim: #a5adb7;
    --line: #d1d9e0; --edge: #818b98; --accent: #0969da; --bad: __BAD__; --bad-text: #b42336;
    --out: #0969da; --in: #8a5a00; --out-bg: #ddf0ff; --in-bg: #fff1cf;
    --near-1: #f7c65b; --near-2: #fde2a3; --near-3: #fff6df; }
  @media (prefers-color-scheme: dark) {
    :root { --fg: #e6edf3; --muted: #9198a1; --bg: #0d1117; --panel: #151b23; --dim: #535b65;
      --line: #3d444d; --edge: #6e7681; --accent: #4493f8; --bad-text: #ff7b84;
      --out: #4493f8; --in: #c98500; --out-bg: #12294a; --in-bg: #35270a;
      --near-1: #624309; --near-2: #3c2d10; --near-3: #201c15; }
  }
  * { box-sizing: border-box; }
  ::selection { background: var(--accent); color: var(--bg); }
  body { margin: 0; height: 100vh; display: flex; flex-direction: column; overflow: hidden;
    font: 14px/1.45 system-ui, sans-serif; color: var(--fg); background: var(--bg); }
  h1, h2, h3, p, ul { margin: 0; padding: 0; }
  ul { list-style: none; }
  button { font: inherit; color: inherit; cursor: pointer; background: var(--bg);
    border: 1px solid var(--line); border-radius: 6px; }
  button:hover:enabled { border-color: var(--fg); }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  .icon { flex: none; width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; }

  .top { display: flex; flex-wrap: wrap; gap: 10px 20px; align-items: center; padding: 10px 20px;
    background: var(--panel); border-bottom: 1px solid var(--line); }
  .top > div:first-child { flex: 1 1 240px; }
  h1 { font-size: 17px; line-height: 1.3; overflow-wrap: anywhere; }
  .top p { color: var(--muted); font-variant-numeric: tabular-nums; }
  .top strong { color: var(--bad-text); font-weight: 600; }
  .top label { display: flex; gap: 8px; align-items: center; cursor: pointer; }
  .top input[type=checkbox] { width: 16px; height: 16px; margin: 0; accent-color: var(--accent); }
  #reset { height: 34px; padding: 0 12px; }
  .search { display: flex; align-items: center; flex: 0 1 380px; height: 34px; padding: 0 3px 0 10px;
    background: var(--bg); border: 1px solid var(--edge); border-radius: 6px; }
  .search:focus-within { border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); }
  .search > .icon { color: var(--muted); }
  .search input { flex: 1; min-width: 0; height: 100%; padding: 0 8px; font: inherit; color: inherit;
    background: none; border: 0; outline: none; }
  .search input::placeholder { color: var(--muted); opacity: 1; }
  .search button { display: grid; place-items: center; width: 28px; height: 26px; padding: 0; background: none; border-color: transparent; }
  .search button:disabled { opacity: 0.4; cursor: default; }
  #found { padding: 0 8px; color: var(--muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
  .spoken { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }

  main { flex: 1; min-height: 0; display: flex; }
  #scroller { flex: 1; min-width: 0; overflow: auto; }
  /* The arrows are painted over the package boxes and under the modules. */
  #map { position: relative; min-height: 100%; padding: 28px 24px; display: flex; flex-direction: column;
    justify-content: safe center; gap: __GAP__px; }
  #arrows { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .row { display: flex; flex-wrap: wrap; justify-content: center; gap: 14px 16px; }
  .package { flex: 0 1 auto; padding: 10px 12px 12px; background: var(--panel); border: 1px solid var(--line); border-radius: 10px; }
  .package h2 { position: relative; z-index: 1; width: fit-content; margin: -2px -4px 6px; padding: 2px 4px; background: var(--panel); border-radius: 4px; font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
  .package div { display: flex; flex-wrap: wrap; gap: 8px; }
  .module { position: relative; z-index: 1; padding: 4px 9px; font: 12.5px/1.45 ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace;
    text-align: left; overflow-wrap: anywhere; }
  .module.focused { border: 2px solid var(--fg); }
  .module.dim { color: var(--dim); }
  .module.match { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
  .module.out { background: var(--out-bg); border-color: var(--out); }
  .module.in { background: var(--in-bg); border-color: var(--in); }
  .module.out.in { background: linear-gradient(90deg, var(--in-bg) 50%, var(--out-bg) 50%); border-color: var(--out) var(--out) var(--in) var(--in); }
  /* What a change can affect: lighter with each step away from the module. */
  .near-1 { background: var(--near-1); border-color: var(--in); }
  .near-2 { background: var(--near-2); border-color: var(--in); }
  .near-3 { background: var(--near-3); border-color: var(--in); }
  .module.why { box-shadow: 0 0 0 2px var(--fg); }
  .module.active { color: var(--bg); background: var(--fg); border-color: var(--fg); }
  .empty { margin: auto; color: var(--muted); }

  .arrow { fill: none; stroke: var(--edge); stroke-width: 1.3; pointer-events: stroke; }
  .arrow.typing { stroke-dasharray: 5 4; }
  .arrow.faint { opacity: 0.3; }
  .arrow.out { stroke: var(--out); stroke-width: 1.6; }
  .arrow.in { stroke: var(--in); stroke-width: 1.6; }
  .arrow.violation { stroke: var(--bad); stroke-width: 2.4; }
  .count { fill: var(--fg); font-size: 11px; text-anchor: middle; paint-order: stroke; stroke: var(--bg); stroke-width: 4px; }

  #details { flex: none; width: 320px; overflow-y: auto; padding: 18px 20px; border-left: 1px solid var(--line); }
  #details header { display: flex; gap: 8px; align-items: flex-start; }
  #details header h2 { flex: 1; padding-top: 3px; font: 600 14px/1.4 ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace; overflow-wrap: anywhere; outline: none; }
  #details header button { display: grid; place-items: center; width: 28px; height: 28px; padding: 0; }
  #details h3 { margin: 22px 0 6px; font-size: 14px; }
  #details h3:first-child { margin-top: 0; }
  #details h3 span { color: var(--muted); font-weight: 400; }
  #details p { color: var(--muted); }
  #details > button { margin-top: 14px; padding: 6px 12px; }
  #details > button + p { margin-top: 14px; }
  #details p + p { margin-top: 8px; }
  #details ul { margin: 0 -8px; }
  #details li button { display: block; width: 100%; padding: 5px 8px; text-align: left; background: none; border-color: transparent; overflow-wrap: anywhere; }
  #details li button:hover { background: var(--panel); }
  #details b { display: block; font: 12.5px/1.45 ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace; }
  #details small { color: var(--muted); font-size: 12px; }
  #details em { font-style: normal; font-size: 12px; font-weight: 600; color: var(--bad-text); }
  .key { display: inline-block; width: 12px; height: 12px; margin-right: 6px; border: 1px solid; border-radius: 3px; vertical-align: -1px; }
  .key.out { background: var(--out-bg); border-color: var(--out); }
  .key.in { background: var(--in-bg); border-color: var(--in); }

  footer { display: flex; flex-wrap: wrap; gap: 4px 32px; justify-content: space-between; padding: 8px 20px;
    font-size: 13px; color: var(--muted); border-top: 1px solid var(--line); }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 20px; }
  .legend li { display: flex; gap: 8px; align-items: center; }
  .legend svg { width: 34px; height: 10px; }
  footer .key { margin: 0 4px 0 2px; }
  @media (max-width: 760px) {
    .search { flex: 1 1 100%; }
    main { flex-direction: column; }
    #map { padding: 20px 12px; }
    #details { width: auto; height: 42%; border-left: 0; border-top: 1px solid var(--line); }
  }
  @media (pointer: coarse) {
    .search { height: 46px; }
    .search button, #reset, #details header button, #details > button { min-width: 44px; height: 44px; }
    .module { min-height: 36px; }
    #details li button { min-height: 44px; }
  }
</style>
</head>
<body>
<header class="top">
  <div>
    <h1>__TITLE__</h1>
    <p>__STATS__</p>
  </div>
  <label><input id="all" type="checkbox" __ALL__> Show all arrows</label>
  <div class="search" role="search">
    <svg class="icon" viewBox="0 0 14 14" aria-hidden="true"><path d="M9.2,9.2 L12.5,12.5 M10.5,6 A4.5,4.5 0 1 1 1.5,6 A4.5,4.5 0 1 1 10.5,6"/></svg>
    <input id="search" type="search" placeholder="Find a module (press /)" aria-label="Find a module" autocomplete="off" spellcheck="false">
    <span id="found" role="status"></span>
    <button id="previous" type="button" aria-label="Previous match" title="Previous match (Shift+Enter)" disabled><svg class="icon" viewBox="0 0 14 14" aria-hidden="true"><path d="M3,9 L7,5 L11,9"/></svg></button>
    <button id="next" type="button" aria-label="Next match" title="Next match (Enter)" disabled><svg class="icon" viewBox="0 0 14 14" aria-hidden="true"><path d="M3,5 L7,9 L11,5"/></svg></button>
  </div>
  <button id="reset" type="button">Reset view</button>
</header>
<main>
<div id="scroller">
<div id="map">
<svg id="arrows" aria-hidden="true">
<defs>
  <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="var(--edge)"/></marker>
  <marker id="arrow-bad" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="11" markerHeight="11" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="var(--bad)"/></marker>
  <marker id="arrow-out" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="var(--out)"/></marker>
  <marker id="arrow-in" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="9" markerHeight="9" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="var(--in)"/></marker>
</defs>
<g id="lines"></g>
</svg>
__MAP__
</div>
</div>
<aside id="details" aria-label="Details"></aside>
</main>
<footer>
__LEGEND__
<p>Rows import from the rows below them, except in cycles. Point at a module to see <span class="key out"></span>what it imports and <span class="key in"></span>what imports it.</p>
</footer>
<script id="imports" type="application/json">__IMPORTS__</script>
<script>
(function () {
  const $ = id => document.getElementById(id);
  const map = $("map"), lines = $("lines"), details = $("details"), search = $("search"), found = $("found"), all = $("all");
  const imports = JSON.parse($("imports").textContent);
  const modules = Array.from(map.querySelectorAll(".module")).sort((a, b) => a.dataset.name < b.dataset.name ? -1 : 1);
  const byName = new Map(modules.map(m => [m.dataset.name, m]));
  const crowded = imports.length >= __CROWDED__;
  const showAllAtFirst = all.checked = all.defaultChecked;
  let selected = null, pointed = null;
  // While the impact of the selected module is shown: the modules it reaches,
  // and the one of them whose way to the selected module is drawn.
  let impact = null, explained = null;

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function shape(tag, attributes) {
    const node = document.createElementNS(lines.namespaceURI, tag);
    Object.entries(attributes).forEach(([key, value]) => node.setAttribute(key, value));
    return node;
  }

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
  function place(module) {
    const origin = map.getBoundingClientRect(), rect = module.getBoundingClientRect();
    return { left: rect.left - origin.left, right: rect.right - origin.left, top: rect.top - origin.top,
      bottom: rect.bottom - origin.top, x: rect.left - origin.left + rect.width / 2, side: Math.min(rect.width / 4, 10) };
  }
  // The four points of a curve from one module to another.
  function curve(from, to) {
    // Bend around the modules in between when one is right above the other.
    const bow = Math.abs(to.x - from.x) < 60 ? 90 : 0;
    if (to.top >= from.bottom) {
      const bend = Math.max((to.top - from.bottom) / 2, 14);
      return [[from.x + from.side, from.bottom], [from.x + from.side + (bend > 40 ? bow : 0), from.bottom + bend], [to.x + to.side + (bend > 40 ? bow : 0), to.top - bend], [to.x + to.side, to.top]];
    }
    if (to.bottom <= from.top) {
      const bend = Math.max((from.top - to.bottom) / 2, 14);
      return [[from.x - from.side, from.top], [from.x - from.side - (bend > 40 ? bow : 0), from.top - bend], [to.x - to.side - (bend > 40 ? bow : 0), to.bottom + bend], [to.x - to.side, to.bottom]];
    }
    const drop = Math.max(from.bottom, to.bottom) + 18 + Math.min(Math.abs(to.x - from.x) / 16, 24);
    const lean = to.x > from.x ? 1 : -1;
    return [[from.x + lean * from.side, from.bottom], [from.x + lean * from.side, drop], [to.x - lean * to.side, drop], [to.x - lean * to.side, to.bottom]];
  }
  function pointOn(points, t) {
    const u = 1 - t, weights = [u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3];
    return [0, 1].map(axis => points.reduce((sum, point, i) => sum + weights[i] * point[axis], 0));
  }
  function draw() {
    const focus = selected || pointed;
    const shown = impact ? (explained ? wayFrom(explained, impact) : []) : imports.filter(i => focus ? i.source === focus || i.target === focus : all.checked || i.violation);
    // Draw imports that break a rule last, so no other arrow hides them.
    shown.sort((a, b) => a.violation - b.violation);
    const places = new Map();
    const placeOf = name => {
      if (!places.has(name)) places.set(name, place(byName.get(name)));
      return places.get(name);
    };
    const labels = [], drawn = document.createDocumentFragment();
    shown.forEach(i => {
      const direction = !focus ? "" : i.source === focus ? "out" : "in";
      const points = curve(placeOf(i.source), placeOf(i.target));
      const path = shape("path", {
        class: ["arrow", direction, i.typing && "typing", i.violation && "violation", crowded && !focus && !i.violation && "faint"].filter(Boolean).join(" "),
        d: "M" + points[0] + " C" + points[1] + " " + points[2] + " " + points[3],
        "marker-end": "url(#arrow" + (i.violation ? "-bad" : direction && "-" + direction) + ")",
      });
      path.appendChild(shape("title", {})).textContent = [i.source + " imports " + i.target].concat(i.places).join("\n");
      drawn.appendChild(path);
      if (i.count > 1) labels.push([points, i.count]);
    });
    // Put each number on its own arrow, clear of the modules and other numbers.
    const taken = labels.length ? modules.map(place) : [];
    labels.forEach(([points, count]) => {
      const half = 4 * String(count).length + 2;
      const boxes = [0.5, 0.35, 0.65, 0.2, 0.8].map(t => {
        const [x, y] = pointOn(points, t);
        return { x, y, left: x - half, right: x + half, top: y - 8, bottom: y + 8 };
      });
      const box = boxes.find(b => !taken.some(o => o.left < b.right && b.left < o.right && o.top < b.bottom && b.top < o.bottom)) || boxes[0];
      taken.push(box);
      drawn.appendChild(shape("text", { class: "count", x: box.x, y: box.y + 4 })).textContent = count;
    });
    lines.replaceChildren(drawn);
  }

  // --- What is highlighted
  function show() {
    const focus = selected || pointed;
    const out = new Set(), into = new Set();
    const way = new Set(impact && explained ? wayFrom(explained, impact).map(i => i.source) : []);
    if (focus && !impact) imports.forEach(i => {
      if (i.source === focus) out.add(i.target);
      if (i.target === focus) into.add(i.source);
    });
    modules.forEach(m => {
      const name = m.dataset.name;
      m.classList.toggle("active", name === focus);
      m.classList.toggle("out", out.has(name));
      m.classList.toggle("in", into.has(name));
      const steps = impact && impact.has(name) ? Math.min(impact.get(name).steps, 3) : 0;
      [1, 2, 3].forEach(n => m.classList.toggle("near-" + n, n === steps));
      m.classList.toggle("why", way.has(name));
      m.classList.toggle("dim", impact ? name !== focus && !steps : focus ? name !== focus && !out.has(name) && !into.has(name) : matches.length > 0 && !matches.includes(m));
      m.setAttribute("aria-pressed", name === selected);
    });
    draw();
  }
  function select(name) {
    selected = name;
    pointed = impact = explained = null;
    show();
    describe();
  }
  function showImpact(on) {
    impact = on ? affectedBy(selected) : null;
    explained = null;
    show();
    describe();
    details.querySelector("#impact").focus();
  }
  function explain(name) {
    explained = name;
    show();
    describe();
    if (name) byName.get(name).scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  function goTo(name) {
    select(name);
    byName.get(name).scrollIntoView({ block: "center", inline: "nearest" });
  }
  modules.forEach(m => {
    m.addEventListener("click", () => {
      const name = m.dataset.name;
      if (impact && impact.has(name)) explain(name === explained ? null : name);
      else select(name === selected ? null : name);
    });
    m.addEventListener("pointerenter", ev => { if (!selected && ev.pointerType !== "touch") { pointed = m.dataset.name; show(); } });
    m.addEventListener("pointerleave", () => { if (pointed) { pointed = null; show(); } });
  });
  map.addEventListener("click", ev => { if (selected && !ev.target.closest(".module")) select(null); });

  // --- The panel
  function section(title, count, key) {
    const heading = element("h3");
    if (key) heading.appendChild(element("i", "", "key " + key));
    heading.append(title + " ");
    if (count !== undefined) heading.appendChild(element("span", String(count)));
    details.appendChild(heading);
  }
  function list(items, empty) {
    if (!items.length) { details.appendChild(element("p", empty)); return; }
    const rows = element("ul");
    items.forEach(item => {
      const button = element("button");
      button.type = "button";
      button.title = (item.places || []).join("\n");
      item.names.forEach(name => {
        // Let long names break after a dot.
        const line = button.appendChild(element("b"));
        name.split(/(?<=\.)/).forEach(part => line.append(part, element("wbr")));
      });
      if (item.violation) button.appendChild(element("em", "Breaks a rule "));
      if (item.note) button.appendChild(element("small", item.note));
      button.addEventListener("click", () => {
        if (impact && item.go !== selected) explain(item.go); else goTo(item.go);
        details.querySelector("h2").focus();
      });
      rows.appendChild(element("li")).appendChild(button);
    });
    details.appendChild(rows);
  }
  function note(i) {
    return [i.typing && "Type checking only", i.count > 1 && i.count + " imports", i.places[0]].filter(Boolean).join(", ");
  }
  function describe() {
    details.replaceChildren();
    details.scrollTop = 0;
    if (selected) describeModule(selected); else describeGraph();
  }
  function describeModule(name) {
    const header = element("header"), title = element("h2", name), close = element("button");
    title.tabIndex = -1;
    close.type = "button";
    close.title = "Close (Esc)";
    close.setAttribute("aria-label", "Close");
    close.innerHTML = '<svg class="icon" viewBox="0 0 14 14" aria-hidden="true"><path d="M3,3 L11,11 M11,3 L3,11"/></svg>';
    close.addEventListener("click", () => { select(null); byName.get(name).focus(); });
    header.append(title, close);
    details.appendChild(header);
    if (imports.some(i => i.target === name && !i.typing)) {
      const button = element("button", impact ? "Back to imports" : "Show impact");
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
    const boxes = new Set(Array.from(impact.keys(), n => byName.get(n).closest(".package")).filter(Boolean));
    details.appendChild(element("p", "Changing it can affect " + impact.size + " of the " + (modules.length - 1) + " other modules" +
      (boxes.size ? ", in " + boxes.size + (boxes.size === 1 ? " package." : " packages.") : ".")));
    details.appendChild(element("p", "This follows imports, so it shows what could break, not what will. Imports for type checking only are left out."));
    if (explained) {
      section("Why " + explained);
      list(wayFrom(explained, impact).map(i => ({ ...i, names: [i.source, "→ " + i.target], go: i.source, note: note(i) })));
    }
    const groups = [];
    impact.forEach(({ steps }, n) => (groups[steps - 1] = groups[steps - 1] || []).push(n));
    groups.forEach((names, index) => {
      section(!index ? "Import it directly" : "Through " + index + (index === 1 ? " other module" : " other modules"), names.length, "near-" + Math.min(index + 1, 3));
      list(names.sort().map(n => ({ names: [n], go: n })));
    });
  }
  function describeGraph() {
    const broken = imports.filter(i => i.violation);
    if (broken.length) {
      section("Imports that break a rule", broken.length);
      list(broken.map(i => ({ places: i.places, names: [i.source, "→ " + i.target], go: i.source, note: note(i) })));
    }
    const users = new Map();
    imports.forEach(i => users.set(i.target, (users.get(i.target) || 0) + 1));
    const most = Array.from(users).filter(([, count]) => count > 1).sort((a, b) => b[1] - a[1]).slice(0, 10);
    if (most.length) {
      section("Most imported");
      list(most.map(([name, count]) => ({ names: [name], go: name, note: "by " + count + " modules" })));
    }
    if (!broken.length && !most.length) details.appendChild(element("p", "Select a module to list its imports."));
  }

  // --- Search
  let matches = [], current = -1;
  function findMatches() {
    const query = search.value.trim().toLowerCase();
    matches = query ? modules.filter(m => m.dataset.name.toLowerCase().includes(query)) : [];
    current = -1;
    modules.forEach(m => m.classList.toggle("match", matches.includes(m)));
    $("previous").disabled = $("next").disabled = !matches.length;
    found.textContent = !query ? "" : matches.length === 1 ? "1 match" : (matches.length || "No") + " matches";
    select(null);
  }
  function goToMatch(step) {
    if (!matches.length) return;
    current = current < 0 && step < 0 ? matches.length - 1 : (current + step + matches.length) % matches.length;
    goTo(matches[current].dataset.name);
    found.textContent = (current + 1) + " of " + matches.length;
    // Screen readers also hear which module that is.
    found.appendChild(element("span", ": " + selected, "spoken"));
  }
  search.addEventListener("input", findMatches);
  search.addEventListener("keydown", ev => {
    if (ev.key !== "Enter" || ev.isComposing) return;
    ev.preventDefault();
    goToMatch(ev.shiftKey ? -1 : 1);
  });
  $("previous").addEventListener("click", () => goToMatch(-1));
  $("next").addEventListener("click", () => goToMatch(1));

  all.addEventListener("change", () => select(null));
  $("reset").addEventListener("click", () => {
    search.value = "";
    all.checked = showAllAtFirst;
    findMatches();
    $("scroller").scrollTo(0, 0);
  });
  window.addEventListener("keydown", ev => {
    if (ev.key === "Escape" && selected) {
      if (explained) explain(null); else if (impact) showImpact(false); else select(null);
    }
    if (ev.key === "/" && document.activeElement !== search && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
      ev.preventDefault();
      search.select();
    }
  });
  new ResizeObserver(draw).observe(map);
  select(null);
})();
</script>
</body>
</html>
"""


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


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
        # Arrows need more room between the rows when all of them are drawn.
        "__GAP__": "22" if crowded else "56",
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

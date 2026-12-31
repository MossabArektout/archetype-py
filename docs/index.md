---
seo_title: 'archetype-py: Architecture Tests for Python, like ArchUnit'
description: >-
  Enforce architecture rules in Python, like ArchUnit does for Java. Forbid imports between layers, catch import cycles, and fail CI with the exact file and line.
title: Architecture tests for Python
hide:
  - navigation
  - toc
---

<div class="ax-hero" markdown>

<div class="ax-hero__copy" markdown>

# Architecture tests for Python

<p class="ax-hero__lead">
Write rules like "the API layer must not import the database" in plain Python,
and fail CI the moment someone breaks one. Think ArchUnit, for Python.
</p>

<div class="ax-hero__actions" markdown>

[Get started](quickstart.md){ .md-button .md-button--primary }
[:fontawesome-brands-github: View on GitHub](https://github.com/MossabArektout/archetype-py){ .md-button }
[Tutorial](tutorial.md){ .md-button }

</div>

<div class="ax-hero__install" markdown>

```bash
pip install archetype-py
```

</div>

</div>

<div class="ax-hero__demo" markdown>

```python title="architecture.py"
from archetype import imports, rule


@rule("api-must-not-import-db")
def api_must_not_import_db() -> None:
    imports("shop.api").must_not_import("shop.db")
```

<div class="ax-terminal" markdown>

```text title="archetype check ."
General
=======
  ✗ api-must-not-import-db
    - shop/api/routes.py:1
        imports shop.db.session
  0 passed, 1 failed
Summary: 0 passed, 1 failed, 0 warned, 0 skipped, 1 total rules.
```

</div>

</div>

</div>

<figure class="ax-video ax-video--map">
  <video controls muted playsinline preload="metadata" poster="assets/demo-map-poster.png" aria-label="Demo of the interactive import map">
    <source src="assets/demo-map.mp4" type="video/mp4">
  </video>
  <figcaption>See what a change can affect. This is the backend of <a href="https://github.com/langgenius/dify">Dify</a>, 3,300 modules: only 3 import this file directly, but a change to it can affect 1,455. Make this map of your own project with <code>archetype graph . --format html &gt; graph.html</code>.</figcaption>
</figure>

<p class="ax-why">
Linters check style, type checkers check types, and tests check behavior.
Nothing checks the <strong>structure</strong> of your code, so it erodes one
reasonable-looking import at a time.
</p>

<div class="ax-features" markdown>

<div class="ax-feature" markdown>

### Layers and boundaries

Keep dependencies flowing one way, internals private, and feature packages independent.

`layers([...]).are_adjacent()`

[Writing rules](rules.md){ .ax-more }

</div>

<div class="ax-feature" markdown>

### No import cycles

Find circular imports anywhere in a package, with the chain of modules behind each one.

`no_cycles("myapp")`

[Rule recipes](recipes.md#no-import-cycles){ .ax-more }

</div>

<div class="ax-feature" markdown>

### Rules from your code

Read the structure your code already has and write rules that pass today.

`archetype init . --infer`

[Inferring rules](rules.md#inferring-rules-from-your-code){ .ax-more }

</div>

<div class="ax-feature" markdown>

### Built for legacy code

Baselines, changed-files mode and dated escalation, so a large codebase can start green.

`@escalate(warn_until="2027-06-30")`

[Adopting archetype](adopting.md){ .ax-more }

</div>

<div class="ax-feature" markdown>

### Runs where you work

The CLI, pytest, pre-commit and GitHub Actions, with annotations on the exact line.

`uses: MossabArektout/archetype-py@v0.8.1`

[CI and integrations](integrations.md){ .ax-more }

</div>

<div class="ax-feature" markdown>

### Plain Python

Write custom checks against the import graph, or run archetype from your own code.

`archetype.run(".")`

[Python API](python-api.md){ .ax-more }

</div>

</div>

## How it works { .ax-section-title }

<p class="ax-section-lead">
Archetype reads your source files without importing or running them.
</p>

<figure class="ax-diagram">
<svg viewBox="0 0 1010 330" role="img" aria-labelledby="ax-how-title ax-how-desc" xmlns="http://www.w3.org/2000/svg">
<title id="ax-how-title">How archetype works</title>
<desc id="ax-how-desc">Archetype reads your Python files, builds a graph of which module imports which, checks the rules in architecture.py against it, and reports each violation with its file and line.</desc>
<defs>
<marker id="ax-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" class="ax-d-accent-fill"/></marker>
<marker id="ax-arrow-ink" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" class="ax-d-muted-fill"/></marker>
<marker id="ax-arrow-bad" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" class="ax-d-bad-fill"/></marker>
</defs>
<!-- 1. Source files -->
<rect class="ax-d-card" x="10" y="20" width="210" height="200" rx="10"/>
<text class="ax-d-label" x="30" y="48">shop/</text>
<g class="ax-d-file"><path d="M32 66h9l4 4v12h-13z"/><text x="56" y="79">api/routes.py</text></g>
<g class="ax-d-file"><path d="M32 100h9l4 4v12h-13z"/><text x="56" y="113">services/orders.py</text></g>
<g class="ax-d-file"><path d="M32 134h9l4 4v12h-13z"/><text x="56" y="147">repositories/…</text></g>
<g class="ax-d-file"><path d="M32 168h9l4 4v12h-13z"/><text x="56" y="181">db/session.py</text></g>
<line class="ax-d-flow" x1="226" y1="120" x2="262" y2="120" marker-end="url(#ax-arrow)"/>
<!-- 2. Import graph -->
<rect class="ax-d-card" x="270" y="20" width="210" height="200" rx="10"/>
<g class="ax-d-node"><rect x="311" y="38" width="114" height="26" rx="13"/><text x="368" y="55">api</text></g>
<g class="ax-d-node"><rect x="311" y="82" width="114" height="26" rx="13"/><text x="368" y="99">services</text></g>
<g class="ax-d-node"><rect x="311" y="126" width="114" height="26" rx="13"/><text x="368" y="143">repositories</text></g>
<g class="ax-d-node ax-d-node--bad"><rect x="311" y="170" width="114" height="26" rx="13"/><text x="368" y="187">db</text></g>
<line class="ax-d-edge" x1="368" y1="65" x2="368" y2="79" marker-end="url(#ax-arrow-ink)"/>
<line class="ax-d-edge" x1="368" y1="109" x2="368" y2="123" marker-end="url(#ax-arrow-ink)"/>
<line class="ax-d-edge" x1="368" y1="153" x2="368" y2="167" marker-end="url(#ax-arrow-ink)"/>
<path class="ax-d-edge ax-d-edge--bad" d="M426 51C470 51 470 183 429 183" marker-end="url(#ax-arrow-bad)"/>
<line class="ax-d-flow" x1="486" y1="120" x2="522" y2="120" marker-end="url(#ax-arrow)"/>
<!-- 3. Rules -->
<rect class="ax-d-card" x="530" y="20" width="210" height="200" rx="10"/>
<text class="ax-d-label" x="550" y="48">architecture.py</text>
<g class="ax-d-code">
<text x="550" y="80"><tspan class="ax-d-kw">@rule</tspan>("layers")</text>
<text x="550" y="102"><tspan class="ax-d-kw">def</tspan> layers_are_strict():</text>
<text x="562" y="124">layers([</text>
<text x="574" y="146"><tspan class="ax-d-str">"shop.api"</tspan>, …,</text>
<text x="574" y="168"><tspan class="ax-d-str">"shop.db"</tspan>,</text>
<text x="562" y="190">]).are_adjacent()</text>
</g>
<line class="ax-d-flow" x1="746" y1="120" x2="782" y2="120" marker-end="url(#ax-arrow)"/>
<!-- 4. Report -->
<rect class="ax-d-term" x="790" y="20" width="210" height="200" rx="10"/>
<circle class="ax-d-dot" cx="808" cy="36" r="4"/><circle class="ax-d-dot" cx="822" cy="36" r="4"/><circle class="ax-d-dot" cx="836" cy="36" r="4"/>
<g class="ax-d-termtext">
<text x="806" y="72"><tspan class="ax-d-bad-text">✗</tspan> layers</text>
<text x="818" y="96">shop/api/routes.py:1</text>
<text x="818" y="118" class="ax-d-dim">imports shop.db.session</text>
<text x="806" y="150" class="ax-d-dim">0 passed, 1 failed</text>
<text x="806" y="196" class="ax-d-bad-text">exit 1</text>
</g>
<!-- Captions -->
<g class="ax-d-step"><circle cx="24" cy="262" r="12"/><text x="24" y="266">1</text></g>
<text class="ax-d-caption" x="44" y="267">Read your code</text>
<text class="ax-d-sub" x="10" y="292">Parsed, never imported or run.</text>
<g class="ax-d-step"><circle cx="284" cy="262" r="12"/><text x="284" y="266">2</text></g>
<text class="ax-d-caption" x="304" y="267">Build the import graph</text>
<text class="ax-d-sub" x="270" y="292">Who imports whom, and on which line.</text>
<g class="ax-d-step"><circle cx="544" cy="262" r="12"/><text x="544" y="266">3</text></g>
<text class="ax-d-caption" x="564" y="267">Check your rules</text>
<text class="ax-d-sub" x="530" y="292">Plain Python in architecture.py.</text>
<g class="ax-d-step"><circle cx="804" cy="262" r="12"/><text x="804" y="266">4</text></g>
<text class="ax-d-caption" x="824" y="267">Report</text>
<text class="ax-d-sub" x="790" y="292">Exact line, exit code for CI.</text>
</svg>
</figure>

<figure class="ax-video">
  <video controls muted playsinline preload="metadata" poster="assets/demo-real-bugs-poster.png">
    <source src="assets/demo-real-bugs.mp4" type="video/mp4">
  </video>
  <figcaption>Two real import-cycle bugs, from <a href="https://github.com/httpie/cli/issues/925">HTTPie issue #925</a> and <a href="https://github.com/psf/requests/commit/2af059797a33a1ee2132ed13e456413c18bc7aa2">Requests commit 2af05979</a>, and the exact files and lines where archetype reports them.</figcaption>
</figure>

## Where to go next { .ax-section-title }

<div class="ax-next" markdown>

[**Quick start**<br>Write your first rule and run it.](quickstart.md)

[**Tutorial**<br>Build a rule set step by step, from the first rule to CI.](tutorial.md)

[**Architecture patterns**<br>Ready-made rules for layered, hexagonal and more.](patterns.md)

[**Adopting archetype**<br>Turn it on in a large codebase without fixing everything first.](adopting.md)

</div>

If archetype caught a bad import before it merged, a ⭐ on [GitHub](https://github.com/MossabArektout/archetype-py) helps other teams find it.

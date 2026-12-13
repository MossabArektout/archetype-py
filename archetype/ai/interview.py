"""A guided questionnaire that turns senior architecture policy into rules.

Seniors answer a small set of questions (interactively or from a TOML answers
file) and Archetype renders a ready-to-run ``architecture.py``. The generated
source is validated by executing it through the real rule engine against the
project's current import graph.

An optional ``--ai-draft`` path lets a senior describe a policy in plain
English and have the configured model draft a rule, which is then compiled and
executed before it is accepted.
"""

from __future__ import annotations

import ast
import keyword
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import click

from archetype.ai.client import LLMClient
from archetype.ai.config import AIConfig
from archetype.ai.errors import AIResponseError
from archetype.ai.prompts import build_rule_draft_messages
from archetype.analysis.git_utils import parse_date_string
from archetype.analysis.imports import build_import_graph
from archetype.analysis.models import RuleResult
from archetype.analysis.path_filters import normalize_exclude_patterns
from archetype.config import load_check_config
from archetype.infer import run_architecture_source
from archetype.init import detect_project_structure

_FULL_IMPORTS = "\n".join(
    [
        "from archetype import escalate, group, imports, rule, since, skip, warn",
        "from archetype.rules import (",
        "    classes_in,",
        "    deprecated,",
        "    functions_in,",
        "    independent,",
        "    layers,",
        "    module,",
        "    no_cycles,",
        "    public_api,",
        ")",
    ]
)

_LIST_FIELDS = {
    "layers",
    "forbidden",
    "independent",
    "internal",
    "public_api",
    "deprecated",
    "class_patterns",
    "fan_in",
    "fan_out",
}
_BOOL_FIELDS = {"no_cycles", "layers_adjacent"}


@dataclass(frozen=True)
class Question:
    """One question in the senior architecture questionnaire."""

    id: str
    group: str
    prompt: str
    kind: str
    default: object
    help: str


QUESTIONS: tuple[Question, ...] = (
    Question(
        id="no_cycles",
        group="Cycles",
        prompt="Forbid import cycles in the project?",
        kind="bool",
        default=True,
        help="Adds no_cycles() scoped to the detected package.",
    ),
    Question(
        id="layers",
        group="Layers",
        prompt="List layers from top (consumers) to bottom (foundation)",
        kind="list",
        default=(),
        help='Example: "myapp.api, myapp.services, myapp.db".',
    ),
    Question(
        id="layers_adjacent",
        group="Layers",
        prompt="Require imports to reach only the immediately next layer?",
        kind="bool",
        default=False,
        help="Uses layers(...).are_adjacent() instead of are_ordered().",
    ),
    Question(
        id="forbidden",
        group="Dependencies",
        prompt="Forbidden dependencies as 'source -> target'",
        kind="list",
        default=(),
        help='Example: "myapp.api -> myapp.db".',
    ),
    Question(
        id="independent",
        group="Independence",
        prompt="Packages that must stay independent of one another",
        kind="list",
        default=(),
        help='Example: "myapp.billing, myapp.orders".',
    ),
    Question(
        id="internal",
        group="Boundaries",
        prompt="Protected internals as 'protected -> allowed parent'",
        kind="list",
        default=(),
        help='Example: "myapp.billing.internal -> myapp.billing".',
    ),
    Question(
        id="public_api",
        group="Public API",
        prompt="Packages whose __all__ defines the public import boundary",
        kind="list",
        default=(),
        help='Example: "myapp.billing".',
    ),
    Question(
        id="deprecated",
        group="Deprecation",
        prompt="Deprecated modules as 'module@YYYY-MM-DD' (date optional)",
        kind="list",
        default=(),
        help='Example: "myapp.legacy@2026-11-01".',
    ),
    Question(
        id="class_patterns",
        group="Naming",
        prompt="Class-name rules as 'module_pattern :: regex'",
        kind="list",
        default=(),
        help='Example: "myapp.models :: [A-Z][A-Za-z0-9]*".',
    ),
    Question(
        id="fan_in",
        group="Coupling",
        prompt="Fan-in limits as 'module_pattern :: max'",
        kind="list",
        default=(),
        help='Example: "myapp.utils :: 30".',
    ),
    Question(
        id="fan_out",
        group="Coupling",
        prompt="Fan-out limits as 'module_pattern :: max'",
        kind="list",
        default=(),
        help='Example: "myapp.api :: 10".',
    ),
    Question(
        id="extra_policy",
        group="Custom",
        prompt="Any additional policy in plain English (optional)",
        kind="text",
        default="",
        help="Use --ai-draft with this text to ask the model for one extra rule.",
    ),
)


@dataclass
class RuleBlock:
    """One rendered rule: its name, group, and body lines."""

    name: str
    group: str
    body: list[str] = field(default_factory=list)


@dataclass
class GeneratedRules:
    """The rule blocks and the imports they require."""

    blocks: list[RuleBlock] = field(default_factory=list)
    base_imports: set[str] = field(default_factory=lambda: {"group", "rule"})
    rule_imports: set[str] = field(default_factory=set)


def _q(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _split_values(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = re.split(r"[,\n]", raw)
    elif isinstance(raw, Sequence):
        parts = [str(item) for item in raw]
    else:
        raise ValueError(f"Expected a string or list of strings, got {type(raw).__name__}.")
    return [part.strip() for part in parts if part and part.strip()]


def _parse_pair(raw: str, *, field_name: str) -> tuple[str, str]:
    match = re.match(r"^\s*(.+?)\s*(?:->|=>)\s*(.+?)\s*$", raw)
    if not match:
        raise ValueError(
            f"Invalid {field_name} entry {raw!r}. Expected 'source -> target'."
        )
    return match.group(1).strip(), match.group(2).strip()


def _parse_limited(raw: str, *, field_name: str) -> tuple[str, int]:
    if "::" not in raw:
        raise ValueError(
            f"Invalid {field_name} entry {raw!r}. Expected 'module_pattern :: number'."
        )
    pattern, raw_limit = raw.split("::", 1)
    try:
        limit = int(raw_limit.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name} limit in {raw!r}: expected an integer.") from exc
    return pattern.strip(), limit


def _parse_class_rule(raw: str) -> tuple[str, str]:
    if "::" not in raw:
        raise ValueError(
            f"Invalid class_patterns entry {raw!r}. Expected 'module_pattern :: regex'."
        )
    pattern, regex = raw.split("::", 1)
    regex = regex.strip()
    try:
        re.compile(regex)
    except re.error as exc:
        raise ValueError(f"Invalid class-name regex {regex!r}: {exc}") from exc
    return pattern.strip(), regex


def _parse_deprecated(raw: str) -> tuple[str, str | None]:
    if "@" not in raw:
        return raw.strip(), None
    module, raw_date = raw.split("@", 1)
    module = module.strip()
    raw_date = raw_date.strip()
    if raw_date:
        parse_date_string(raw_date)
        return module, raw_date
    return module, None


def _list_call(prefix: str, items: Sequence[str], suffix: str = "") -> list[str]:
    lines = [f"{prefix}("]
    lines.append("    [")
    lines.extend(f"        {_q(item)}," for item in items)
    lines.append("    ]")
    lines.append(f"){suffix}")
    return lines


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "rule"


def generate_rules(
    answers: Mapping[str, object],
    *,
    scope: str = "",
) -> GeneratedRules:
    """Turn questionnaire answers into deterministic Archetype rules."""
    generated = GeneratedRules()
    used: set[str] = set()

    def add(name: str, group: str, body: list[str], *, base: str | None = None, rule_api: str | None = None) -> None:
        candidate = name
        counter = 2
        while candidate in used:
            candidate = f"{name}-{counter}"
            counter += 1
        used.add(candidate)
        generated.blocks.append(RuleBlock(name=candidate, group=group, body=body))
        if base:
            generated.base_imports.add(base)
        if rule_api:
            generated.rule_imports.add(rule_api)

    if bool(answers.get("no_cycles", False)):
        call = f"no_cycles({_q(scope)})" if scope else "no_cycles()"
        add("no-import-cycles", "Cycles", [call], rule_api="no_cycles")

    layers = _split_values(answers.get("layers"))
    if len(layers) >= 2:
        ordered = bool(answers.get("layers_adjacent", False))
        method = "are_adjacent" if ordered else "are_ordered"
        add(
            "layers-flow-downward",
            "Layers",
            _list_call("layers", layers, f".{method}()"),
            rule_api="layers",
        )

    for raw in _split_values(answers.get("forbidden")):
        source, target = _parse_pair(raw, field_name="forbidden")
        add(
            f"{_slug(source)}-must-not-import-{_slug(target)}",
            "Dependencies",
            [f"imports({_q(source)}).must_not_import({_q(target)})"],
            base="imports",
        )

    independent = _split_values(answers.get("independent"))
    if len(independent) >= 2:
        add(
            "independent-packages",
            "Independence",
            _list_call("independent", independent),
            rule_api="independent",
        )

    for raw in _split_values(answers.get("internal")):
        protected, parent = _parse_pair(raw, field_name="internal")
        add(
            f"protect-{_slug(protected)}",
            "Boundaries",
            [f"module({_q(protected)}).only_imported_within({_q(parent)})"],
            rule_api="module",
        )

    for raw in _split_values(answers.get("public_api")):
        package = raw.strip()
        add(
            f"public-api-{_slug(package)}",
            "Public API",
            [f"public_api({_q(package)}).enforce()"],
            rule_api="public_api",
        )

    for raw in _split_values(answers.get("deprecated")):
        module, sunset = _parse_deprecated(raw)
        arguments = [_q(module)]
        if sunset:
            arguments.append(f"sunset={_q(sunset)}")
        add(
            f"deprecated-{_slug(module)}",
            "Deprecation",
            [f"deprecated({', '.join(arguments)})"],
            rule_api="deprecated",
        )

    for raw in _split_values(answers.get("class_patterns")):
        pattern, regex = _parse_class_rule(raw)
        add(
            f"class-names-{_slug(pattern)}",
            "Naming",
            [f"classes_in({_q(pattern)}).all_match({_q(regex)})"],
            rule_api="classes_in",
        )

    for raw in _split_values(answers.get("fan_in")):
        pattern, limit = _parse_limited(raw, field_name="fan_in")
        add(
            f"fan-in-{_slug(pattern)}",
            "Coupling",
            [f"imports({_q(pattern)}).fan_in_at_most({limit})"],
            base="imports",
        )

    for raw in _split_values(answers.get("fan_out")):
        pattern, limit = _parse_limited(raw, field_name="fan_out")
        add(
            f"fan-out-{_slug(pattern)}",
            "Coupling",
            [f"imports({_q(pattern)}).fan_out_at_most({limit})"],
            base="imports",
        )

    return generated


def _function_name(rule_name: str, used: set[str]) -> str:
    base = re.sub(r"\W+", "_", rule_name).strip("_").lower() or "rule"
    if base[0].isdigit() or keyword.iskeyword(base):
        base = f"rule_{base}"
    name = base
    counter = 2
    while name in used:
        name = f"{base}_{counter}"
        counter += 1
    used.add(name)
    return name


def _render_blocks(blocks: Sequence[RuleBlock], *, indent: str = "") -> list[str]:
    lines: list[str] = []
    used_functions: set[str] = set()
    current_group: str | None = None
    for block in blocks:
        if block.group != current_group:
            if current_group is not None:
                lines.append("")
            lines.append(f"{indent}with group({_q(block.group)}):")
            current_group = block.group
        lines.append(f"{indent}    @rule({_q(block.name)})")
        lines.append(f"{indent}    def {_function_name(block.name, used_functions)}() -> None:")
        lines.extend(f"{indent}        {line}" for line in block.body)
        lines.append("")
    return lines


def _import_lines(
    base_imports: set[str],
    rule_imports: set[str],
    *,
    indent: str = "",
) -> list[str]:
    lines: list[str] = []
    if base_imports:
        lines.append(f"{indent}from archetype import {', '.join(sorted(base_imports))}")
    if rule_imports:
        lines.append(f"{indent}from archetype.rules import {', '.join(sorted(rule_imports))}")
    return lines


def render_architecture(
    generated: GeneratedRules,
    *,
    scope: str,
    source: str = "archetype ai interview",
) -> str:
    """Render a complete architecture.py from generated rules."""
    subject = scope or "this project"
    header = [
        f'"""Architecture rules for {subject}, generated by `{source}`.',
        "",
        "Review, rename, or delete these rules freely. They are ordinary",
        "Archetype rules and are enforced by `archetype check`.",
        '"""',
        "",
    ]
    lines = [
        *header,
        *_import_lines(generated.base_imports, generated.rule_imports),
        "",
        "",
        *_render_blocks(generated.blocks),
    ]
    return "\n".join(lines).rstrip() + "\n"


def render_fragment(generated: GeneratedRules, *, source: str = "archetype ai interview") -> str:
    """Render a rule fragment suitable for appending to an existing file."""
    lines = [
        "# >>> Added by archetype ai interview >>>",
        f"# Source: {source}",
        *_import_lines(generated.base_imports, generated.rule_imports),
        "",
        *_render_blocks(generated.blocks),
        "# <<< Added by archetype ai interview <<<",
    ]
    return "\n".join(lines).rstrip() + "\n"


def render_answers_template() -> str:
    """Render a commented TOML template seniors can fill in."""
    lines = [
        "# Archetype senior architecture questionnaire",
        "# Fill in the answers and run:",
        "#   archetype ai interview . --answers answers.toml",
        "",
        "# Forbid import cycles in the detected package.",
        "no_cycles = true",
        "",
        "# Layers from top (consumers) to bottom (foundation).",
        'layers = []  # e.g. ["myapp.api", "myapp.services", "myapp.db"]',
        "layers_adjacent = false",
        "",
        "# Forbidden dependency edges.",
        'forbidden = []  # e.g. ["myapp.api -> myapp.db"]',
        "",
        "# Packages that must never import one another.",
        'independent = []  # e.g. ["myapp.billing", "myapp.orders"]',
        "",
        "# Protected internals and the parent allowed to import them.",
        'internal = []  # e.g. ["myapp.billing.internal -> myapp.billing"]',
        "",
        "# Packages whose __all__ defines the public import boundary.",
        'public_api = []  # e.g. ["myapp.billing"]',
        "",
        "# Deprecated modules, optionally with a sunset date.",
        'deprecated = []  # e.g. ["myapp.legacy@2026-11-01"]',
        "",
        "# Class-name rules as 'module_pattern :: regex'.",
        'class_patterns = []  # e.g. ["myapp.models :: [A-Z][A-Za-z0-9]*"]',
        "",
        "# Coupling limits.",
        'fan_in = []  # e.g. ["myapp.utils :: 30"]',
        'fan_out = []  # e.g. ["myapp.api :: 10"]',
        "",
        "# A policy in plain English; use with: archetype ai interview --ai-draft",
        'extra_policy = ""',
        "",
    ]
    return "\n".join(lines)


def load_answers(path: Path) -> dict[str, object]:
    """Load and validate answers from a TOML file."""
    try:
        payload = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid answers file {path.name}: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"Unable to read answers file {path.name}: {exc}") from exc

    known = {question.id for question in QUESTIONS}
    unknown = sorted(set(payload) - known)
    if unknown:
        raise ValueError(
            f"Unknown answer key(s) in {path.name}: {', '.join(unknown)}. "
            f"Known keys: {', '.join(sorted(known))}."
        )

    answers: dict[str, object] = {}
    for question in QUESTIONS:
        if question.id not in payload:
            continue
        raw = payload[question.id]
        if question.id in _BOOL_FIELDS:
            if not isinstance(raw, bool):
                raise ValueError(f"Answer '{question.id}' must be a boolean.")
            answers[question.id] = raw
        elif question.id in _LIST_FIELDS:
            answers[question.id] = _split_values(raw)
        else:
            if not isinstance(raw, str):
                raise ValueError(f"Answer '{question.id}' must be a string.")
            answers[question.id] = raw
    return answers


def interactive_answers() -> dict[str, object]:
    """Ask the questionnaire interactively."""
    answers: dict[str, object] = {}
    for question in QUESTIONS:
        click.echo(f"\n[{question.group}] {question.help}")
        if question.kind == "bool":
            answers[question.id] = click.confirm(
                question.prompt,
                default=bool(question.default),
            )
        elif question.kind == "list":
            raw = click.prompt(
                question.prompt + " (comma-separated, blank to skip)",
                default="",
                show_default=False,
            )
            answers[question.id] = _split_values(raw)
        else:
            answers[question.id] = click.prompt(
                question.prompt,
                default=str(question.default),
                show_default=False,
            )
    return answers


def validate_generated_source(project_root: Path, source: str) -> list[RuleResult]:
    """Execute generated source against the project's current import graph."""
    root = project_root.resolve()
    structure = detect_project_structure(root)
    analysis = root / "src" if structure.get("layout") == "src" else root
    excludes = normalize_exclude_patterns(load_check_config(root).exclude_patterns)
    graph = build_import_graph(analysis, exclude_patterns=excludes)
    return run_architecture_source(
        source,
        graph,
        analysis_root=analysis,
        project_root=root,
    )


def summarize_validation(results: Sequence[RuleResult]) -> list[str]:
    """Summarize validation results for CLI output."""
    lines: list[str] = []
    for result in results:
        if result.skipped:
            lines.append(f"  - {result.name}: skipped")
        elif result.error is not None:
            lines.append(f"  - {result.name}: ERROR {result.error}")
        elif not result.passed and not result.warned:
            count = len(result.violations)
            lines.append(f"  - {result.name}: {count} existing violation(s)")
        else:
            lines.append(f"  - {result.name}: ok")
    return lines


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def draft_rule_with_ai(
    policy_text: str,
    *,
    config: AIConfig,
    standards: str,
    scope: str,
    project_root: Path,
    client: LLMClient | None = None,
) -> tuple[str, list[RuleResult]]:
    """Ask the model to draft a rule and validate it before returning it."""
    messages = build_rule_draft_messages(
        policy_text=policy_text,
        standards=standards,
        scope=scope,
    )
    drafter = client or LLMClient(config)
    code = _strip_code_fences(drafter.complete(messages, temperature=0.0))
    if not code.strip():
        raise AIResponseError("The model returned an empty rule draft.")

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise AIResponseError(f"The drafted rule is not valid Python: {exc}") from exc
    if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in tree.body):
        raise AIResponseError("The drafted response did not contain a rule function.")

    validation_source = f"{_FULL_IMPORTS}\n\n{code}\n"
    results = validate_generated_source(project_root, validation_source)
    errors = [result for result in results if result.error is not None]
    if errors:
        details = "; ".join(f"{result.name}: {result.error}" for result in errors)
        raise AIResponseError(f"The drafted rule failed validation: {details}")
    return code, results

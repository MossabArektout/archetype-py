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
import json
import keyword
import re
import tempfile
import tomllib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import click

import archetype
from archetype.ai.client import LLMClient
from archetype.ai.config import AIConfig
from archetype.ai.errors import AIResponseError
from archetype.ai.prompts import build_rule_draft_messages
from archetype.ai.safety import validate_rule_source
from archetype.analysis.git_utils import parse_date_string
from archetype.analysis.models import RuleResult
from archetype.config import load_check_config

_FULL_IMPORTS = "\n".join(
    [
        "from archetype import group, imports, rule",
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
    # json.dumps escapes quotes, backslashes and control characters (newlines
    # included), and every JSON string literal is also a valid Python one.
    # ensure_ascii=False keeps non-BMP characters intact: JSON would write them
    # as surrogate pairs, which Python reads as two separate characters.
    return json.dumps(text, ensure_ascii=False)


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


def rule_names(source: str) -> set[str]:
    """Return the names of the rules declared with ``@rule("...")`` in ``source``.

    The source is parsed, never executed. Source that does not parse yields no
    names; loading it fails with a clearer message later.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            target = decorator.func
            called = target.id if isinstance(target, ast.Name) else getattr(target, "attr", None)
            if called != "rule":
                continue
            candidates = list(decorator.args[:1]) + [
                kw.value for kw in decorator.keywords if kw.arg == "name"
            ]
            for candidate in candidates:
                if isinstance(candidate, ast.Constant) and isinstance(candidate.value, str):
                    names.add(candidate.value)
    return names


def generate_rules(
    answers: Mapping[str, object],
    *,
    scope: str = "",
    reserved_names: Collection[str] = (),
) -> GeneratedRules:
    """Turn questionnaire answers into deterministic Archetype rules.

    ``reserved_names`` are rule names that already exist in the file the rules
    will be appended to. Generated rules never take one of them: the name gets
    a numeric suffix instead, as it does for two generated rules that collide.
    """
    generated = GeneratedRules()
    used: set[str] = set(reserved_names)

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


VALIDATION_OK = "OK"
VALIDATION_FAILS = "FAILS"
VALIDATION_MISSING = "MISSING"
VALIDATION_ERROR = "ERROR"
_FLAGGED_STATUSES = frozenset({VALIDATION_MISSING, VALIDATION_FAILS})
_MISSING_MARKER = "matched 0 modules"


def validate_generated_source(project_root: Path, source: str) -> list[RuleResult]:
    """Execute generated source against the project's current import graph.

    The source is written to a throwaway file outside the project and loaded
    through the public runner, so generated rules see the same import graph,
    exclude patterns, and src-layout handling as ``archetype check``.
    """
    root = project_root.resolve()
    settings = load_check_config(root)
    with tempfile.TemporaryDirectory(prefix="archetype-ai-") as tmpdir:
        rules_file = Path(tmpdir) / "architecture.py"
        rules_file.write_text(source, encoding="utf-8")
        try:
            report = archetype.run(
                root,
                rules=rules_file,
                use_cache=False,
                config=False,
                exclude=settings.exclude_patterns,
                include_type_checking=settings.include_type_checking_imports,
            )
        except Exception as exc:
            raise ValueError(f"Unable to load the generated rules: {exc}") from exc
    return report.results


def validate_new_rules(
    project_root: Path,
    source: str,
    new_names: Collection[str],
) -> list[RuleResult]:
    """Validate a merged file but return only the results for the new rules.

    The whole file still has to load, so a syntax error or a rule name that is
    registered twice is reported. What the caller acts on, though, is limited
    to ``new_names``: a rule that was already in the file and has existing
    violations, or errors on its own, must not stop new rules that pass from
    being written.
    """
    wanted = set(new_names)
    results = validate_generated_source(project_root, source)
    selected = [result for result in results if result.name in wanted]
    absent = sorted(wanted - {result.name for result in selected})
    if absent:
        raise ValueError(
            "These generated rules did not load: " + ", ".join(absent) + "."
        )
    return selected


def classify_result(result: RuleResult) -> str:
    """Classify a validation result as ERROR, MISSING, FAILS or OK.

    ``MISSING`` means a rule's import pattern matched no modules in the graph,
    which usually signals a typo or a stale reference. The DSL reports that as
    a warning, so it has to be detected from ``violation_context`` rather than
    from the pass/fail flag alone.
    """
    if result.error is not None:
        return VALIDATION_ERROR
    if any(_MISSING_MARKER in message for message in result.violation_context):
        return VALIDATION_MISSING
    if result.violations:
        return VALIDATION_FAILS
    return VALIDATION_OK


def overall_validation_status(results: Sequence[RuleResult]) -> str:
    """Return the most severe status across all results."""
    statuses = {classify_result(result) for result in results}
    for status in (VALIDATION_ERROR, VALIDATION_MISSING, VALIDATION_FAILS):
        if status in statuses:
            return status
    return VALIDATION_OK


def is_flagged(results: Sequence[RuleResult]) -> bool:
    """True when validation produced anything but clean passes."""
    return overall_validation_status(results) in _FLAGGED_STATUSES


def summarize_validation(results: Sequence[RuleResult]) -> list[str]:
    """Summarize validation results for CLI output."""
    lines: list[str] = []
    for result in results:
        status = classify_result(result)
        if result.skipped:
            lines.append(f"  - {result.name}: skipped")
        elif status == VALIDATION_ERROR:
            lines.append(f"  - {result.name}: ERROR {result.error}")
        elif status == VALIDATION_MISSING:
            lines.append(f"  - {result.name}: MISSING")
            for message in result.violation_context:
                if _MISSING_MARKER in message:
                    lines.append(f"      {message}")
        elif status == VALIDATION_FAILS:
            count = len(result.violations)
            lines.append(f"  - {result.name}: {count} existing violation(s)")
        else:
            lines.append(f"  - {result.name}: ok")
    return lines


def _rejection_detail(result: RuleResult) -> str:
    if result.error is not None:
        return f"{result.name}: ERROR {result.error}"
    messages = [
        message
        for message in result.violation_context
        if _MISSING_MARKER in message
    ]
    return f"{result.name}: MISSING {'; '.join(messages)}"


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
        validate_rule_source(code)
    except ValueError as exc:
        raise AIResponseError(f"The drafted rule was rejected: {exc}") from exc

    validation_source = f"{_FULL_IMPORTS}\n\n{code}\n"
    results = validate_generated_source(project_root, validation_source)
    rejected = [
        result
        for result in results
        if classify_result(result) in (VALIDATION_ERROR, VALIDATION_MISSING)
    ]
    if rejected:
        details = "; ".join(_rejection_detail(result) for result in rejected)
        raise AIResponseError(f"The drafted rule failed validation: {details}")
    return code, results

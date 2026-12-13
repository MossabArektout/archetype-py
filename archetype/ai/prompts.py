"""Prompt construction for AI-assisted architecture review.

The reviewer is deliberately grounded: it receives the project's declared
rules, a factual import-graph summary built by Archetype itself, and the
source under review. It is asked to answer a fixed set of hard architecture
questions and to return strict JSON so results can be reported and gated
deterministically.
"""

from __future__ import annotations

from collections.abc import Sequence

# Hard questions a senior reviewer should be able to answer about a change.
# They are intentionally about architecture, not style or formatting.
HARD_QUESTIONS: tuple[str, ...] = (
    "Does any lower or inner layer import a higher or outer layer, directly or transitively?",
    "Does the change bypass an intended boundary by reaching into an internal/private module?",
    "Does it create a new import cycle, or lengthen an existing one?",
    "Does a module that should be independent now depend on a sibling feature package?",
    "Does the change make a domain/use-case layer depend on a framework, database, HTTP, or SDK detail?",
    "Are transaction, retry, or side-effect boundaries still owned by the layer the standards assign them to?",
    "Does it leak a persistence model, ORM entity, or provider-specific object across a boundary that should be pure?",
    "Is authentication/authorization enforced at the boundary the standards require, rather than deeper down?",
    "Does it introduce hidden coupling through shared mutable state, globals, singletons, or import-time side effects?",
    "Does it duplicate an existing abstraction or create a parallel hierarchy instead of reusing the intended seam?",
    "Does it invert a dependency that should point inward, forcing a stable module to know an unstable one?",
    "Does it make a module a god module by combining orchestration, domain logic, and I/O in one place?",
    "Does it increase fan-in or fan-out past what the declared standards allow?",
    "Does it introduce an async/sync, thread, or event-loop boundary violation?",
    "Does it weaken testability by removing a seam or requiring heavy integration to verify behavior?",
    "Does it conflict with a declared naming, public-API, or deprecated-module policy?",
    "Is the direction of a new event/command/message consistent with the declared data flow?",
    "Would removing this change later require edits across many unrelated modules?",
    "Does it handle failure at the correct boundary instead of swallowing or translating errors too early/late?",
    "Does it expose a secret, credential, or environment-specific detail across a layer that should not know it?",
)

DEFAULT_SYSTEM_PROMPT = (
    "You are a principal software architect performing a strict but fair code review. "
    "You review a change against the project's declared architecture standards. "
    "You must ground every finding in the supplied standards, import-graph facts, and code. "
    "Never invent files, line numbers, rules, or dependencies that are not present in the input. "
    "If the evidence is insufficient, say so in the summary instead of guessing. "
    "Prefer a small number of high-signal findings over a long list of weak ones. "
    "Return ONLY a single valid JSON object, with no markdown and no prose outside the JSON."
)

_OUTPUT_SCHEMA = """{
  "summary": "one short paragraph describing the overall architectural verdict",
  "findings": [
    {
      "severity": "high | medium | low | info",
      "rule": "the declared rule or standard that is at risk, or null",
      "file": "repository-relative path from the input, or null",
      "line": 123,
      "summary": "what is wrong and why it matters architecturally",
      "suggestion": "the smallest concrete change that would resolve it",
      "question": "a pointed question the author must answer, or null",
      "confidence": 0.0
    }
  ],
  "questions": [
    "any additional hard questions the author should answer about this change"
  ]
}"""


def _bulleted(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def build_review_messages(
    *,
    project_name: str,
    scope: str,
    standards: str,
    graph_facts: str,
    code_blocks: str,
    extra_questions: Sequence[str] = (),
    max_questions: int = 20,
) -> list[dict[str, str]]:
    """Build the chat messages sent to the model for one review."""
    extras = list(extra_questions)
    hard_budget = max(0, max_questions - len(extras))
    questions = [*HARD_QUESTIONS[:hard_budget], *extras]
    user_sections = [
        f"PROJECT: {project_name} (architecture scope: {scope or 'whole repository'})",
        "",
        "DECLARED ARCHITECTURE STANDARDS",
        "These are the rules seniors defined for this repository. Treat them as authoritative.",
        "```text",
        standards.strip() or "(no architecture.py or ARCHITECTURE.md was found)",
        "```",
        "",
        "IMPORT GRAPH FACTS (produced by static analysis, not by you)",
        graph_facts.strip() or "(graph facts unavailable)",
        "",
        "HARD QUESTIONS TO ANSWER",
        _bulleted(questions),
        "",
        "CODE UNDER REVIEW",
        code_blocks.strip() or "(no code was supplied)",
        "",
        "TASK",
        "Review the code against the declared standards and the graph facts.",
        "For each real violation, cite the exact file and line from the provided code,",
        "name the rule or standard at risk, and give the smallest concrete fix.",
        "Also list pointed questions the author must answer before this is safe to merge.",
        "",
        "OUTPUT",
        "Return a single JSON object exactly matching this schema:",
        _OUTPUT_SCHEMA,
    ]
    return [
        {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(user_sections)},
    ]


def build_rule_draft_messages(
    *,
    policy_text: str,
    standards: str,
    scope: str,
) -> list[dict[str, str]]:
    """Build messages asking the model to draft one Archetype rule."""
    system = (
        "You write Archetype architecture rules as Python code. "
        "Output only the code, with no markdown fences and no explanation. "
        "Use only the public API shown. Never invent functions or arguments."
    )
    user = "\n".join(
        [
            f"ARCHITECTURE SCOPE: {scope or 'whole repository'}",
            "",
            f"POLICY TO ENCODE: {policy_text.strip()}",
            "",
            "EXISTING STANDARDS (for context and naming):",
            "```text",
            standards.strip() or "(none)",
            "```",
            "",
            "AVAILABLE ARCHETYPE API",
            "from archetype import imports, rule, group, warn, skip, since, escalate",
            "from archetype.rules import layers, module, independent, no_cycles, public_api, deprecated, classes_in, functions_in",
            "",
            "imports(pattern).must_not_import(target)",
            "imports(pattern).must_not_depend_on(target)",
            "imports(pattern).must_only_import_from(*targets)",
            "imports(pattern).max_depth(n)",
            "imports(pattern).fan_in_at_most(n)",
            "imports(pattern).fan_out_at_most(n)",
            "layers([top, ..., bottom]).are_ordered()",
            "layers([top, ..., bottom]).are_adjacent()",
            "module(protected).only_imported_within(parent)",
            "independent([pkg_a, pkg_b, ...])",
            "no_cycles(scope)",
            "public_api(package).enforce()",
            "deprecated(module, sunset='YYYY-MM-DD', reason='...')",
            "classes_in(pattern).all_match('Regex')",
            "functions_in(pattern).must_include('name')",
            "",
            "OUTPUT REQUIREMENTS",
            "- Emit one @rule('kebab-case-name') function with a -> None annotation.",
            "- Use double quotes for module names.",
            "- Do not emit imports; the caller adds them.",
            "- Keep the rule deterministic and based only on the import graph or AST.",
        ]
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]

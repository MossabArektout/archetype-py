"""Prompt construction for AI-assisted rule drafting.

The draft is deliberately constrained: the model is shown the public Archetype
API and asked to emit a single rule as Python code so it can be inspected and
validated before anything runs it.
"""

from __future__ import annotations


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

"""Archetype self-check rules for this repository."""

from archetype import imports, rule
from archetype.rules import independent, layers, no_cycles


@rule("analysis must not import dsl")
def analysis_not_import_dsl() -> None:
    imports("archetype.analysis").must_not_import("archetype.dsl")


@rule("plugin must not import rules")
def plugin_not_import_rules() -> None:
    imports("archetype.plugin").must_not_import("archetype.rules")


@rule("rules must not import plugin")
def rules_not_import_plugin() -> None:
    imports("archetype.rules").must_not_import("archetype.plugin")


@rule("core must not import ai")
def core_not_import_ai() -> None:
    imports("archetype.analysis").must_not_import("archetype.ai")
    imports("archetype.dsl").must_not_import("archetype.ai")
    imports("archetype.rules").must_not_import("archetype.ai")
    imports("archetype.plugin").must_not_import("archetype.ai")
    imports("archetype.api").must_not_import("archetype.ai")


@rule("core layers are ordered")
def core_layers_are_ordered() -> None:
    layers(["archetype.check", "archetype.rules", "archetype.dsl", "archetype.analysis"]).are_ordered()


@rule("no import cycles")
def no_import_cycles() -> None:
    no_cycles("archetype")


@rule("rule modules are independent")
def rule_modules_are_independent() -> None:
    independent(
        [
            "archetype.rules.boundaries",
            "archetype.rules.cycles",
            "archetype.rules.deprecated",
            "archetype.rules.independence",
            "archetype.rules.layers",
            "archetype.rules.naming",
            "archetype.rules.public_api",
        ]
    )

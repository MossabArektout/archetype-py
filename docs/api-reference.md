# API reference

Generated from the docstrings in the source code. For a guided introduction, see [Writing rules](rules.md) and [Python API and custom checks](python-api.md).

Everything on this page is importable from `archetype`, except the built-in rules, which come from `archetype.rules`.

## Defining rules

::: archetype.rule.rule

::: archetype.rule.group

::: archetype.rule.warn

::: archetype.rule.skip

::: archetype.rule.since

::: archetype.rule.escalate

::: archetype.rule.use

## Selecting imports

::: archetype.dsl.query.imports

::: archetype.dsl.query.ImportQuery

## Built-in rules

::: archetype.rules.layers.layers

::: archetype.rules.layers.LayerOrderRule

::: archetype.rules.independence.independent

::: archetype.rules.cycles.no_cycles

::: archetype.rules.boundaries.module

::: archetype.rules.boundaries.ModuleBoundaryRule

::: archetype.rules.public_api.public_api

::: archetype.rules.public_api.PublicApiRule

::: archetype.rules.deprecated.deprecated

::: archetype.rules.naming.classes_in

::: archetype.rules.naming.ClassesInQuery

::: archetype.rules.naming.functions_in

::: archetype.rules.naming.FunctionsInQuery

## Running checks

::: archetype.api.run

::: archetype.api.Report

::: archetype.analysis.models.RuleResult

## Projects and custom checks

::: archetype.project.Project

::: archetype.project.using_project

::: archetype.dsl.query.current_project

::: archetype.dsl.query.load_project

::: archetype.analysis.models.Violation

::: archetype.analysis.models.fail

::: archetype.analysis.models.ArchitectureViolation

"""Ready-made rule sets for common architecture styles.

A preset turns one call into named rules. Pass it to ``use()`` in
``architecture.py``::

    from archetype import use
    from archetype.presets import django_apps, hexagonal, layered

    use(layered(["api", "services", "repositories", "db"], root="myapp"))

    use(
        hexagonal(
            domain="domain",
            application="application",
            adapters="adapters",
            root="myapp",
            forbid_external_in_domain=["django", "sqlalchemy"],
        )
    )

    use(django_apps("mysite", shared=["mysite.core"]))

Each rule gets a name that starts with the preset's ``name``, such as
``layered-layers-point-down``, so it can be selected with ``--rule``,
switched off or made a warning in ``archetype.toml``, and reported like a
rule written by hand. Two presets of the same kind in one project need
different ``name`` values, because rule names must be unique.

Arguments are checked when the preset is built, so a typo in a pattern
fails when ``architecture.py`` is loaded, before any rule runs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass

import archetype.dsl.query as query_module
from archetype.analysis.deadline import check_deadline
from archetype.analysis.models import ArchitectureViolation, Violation
from archetype.analysis.pattern import matches_pattern, validate_pattern
from archetype.dsl.query import current_project, imports
from archetype.rule import RuleFn, _get_current_group, _make_rule
from archetype.rules.cycles import no_cycles
from archetype.rules.independence import independent
from archetype.rules.layers import layers

__all__ = ["Preset", "django_apps", "hexagonal", "layered"]


@dataclass(frozen=True)
class Preset:
    """The rules one preset call produced, ready to pass to ``use()``.

    Iterating a preset yields its rule functions in the order they run.
    """

    name: str
    rules: tuple[RuleFn, ...]

    def __iter__(self) -> Iterator[RuleFn]:
        return iter(self.rules)

    def __len__(self) -> int:
        return len(self.rules)

    @property
    def rule_names(self) -> list[str]:
        """The names the rules are registered and reported under."""
        return [getattr(func, "_rule_name") for func in self.rules]

    def __repr__(self) -> str:
        return f"Preset({self.name!r}, rules={self.rule_names!r})"


class _PresetBuilder:
    """Collects the rules of one preset under a common name prefix and group."""

    def __init__(self, name: str, group: str | None) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("A preset name must be a non-empty string.")
        self.name = name
        self.group = group if group is not None else _get_current_group()
        self._rules: list[RuleFn] = []

    def add(self, suffix: str, description: str, body: RuleFn) -> None:
        rule_name = f"{self.name}-{suffix}"
        body.__name__ = rule_name.replace("-", "_")
        body.__qualname__ = body.__name__
        body.__doc__ = description
        self._rules.append(_make_rule(rule_name, body, group_name=self.group))

    def build(self) -> Preset:
        return Preset(self.name, tuple(self._rules))


# --------------------------------------------------------------------------
# Argument checks. Presets run inside architecture.py, so a mistake is
# reported when it is loaded, with the argument named.
# --------------------------------------------------------------------------


def _pattern(value: object, *, argument: str) -> str:
    if not isinstance(value, str):
        raise TypeError(
            f"{argument} must be a module pattern string, got {type(value).__name__}."
        )
    validate_pattern(value)
    return value


def _patterns(values: object, *, argument: str) -> list[str]:
    if isinstance(values, str):
        raise TypeError(
            f"{argument} must be a list of module patterns, not a string: use [{values!r}]."
        )
    if not isinstance(values, Iterable):
        raise TypeError(
            f"{argument} must be a list of module patterns, got {type(values).__name__}."
        )
    patterns = [_pattern(value, argument=argument) for value in values]
    duplicates = sorted(
        {pattern for pattern in patterns if patterns.count(pattern) > 1}
    )
    if duplicates:
        raise ValueError(
            f"{argument} lists {', '.join(repr(d) for d in duplicates)} more than once."
        )
    return patterns


def _qualify(root: str | None, pattern: str) -> str:
    return pattern if root is None else f"{root}.{pattern}"


def _root(root: object) -> str | None:
    if root is None:
        return None
    return _package(root, argument="root")


def _package(value: object, *, argument: str) -> str:
    package = _pattern(value, argument=argument)
    if "*" in package:
        raise ValueError(
            f"{argument} must name one package, without wildcards: got {package!r}."
        )
    return package


def _collect(checks: Iterable[Callable[[], None]]) -> list[Violation]:
    """Run several built-in checks and gather all their violations.

    One rule then reports every problem it found, not only those of the
    first check that failed.
    """
    violations: list[Violation] = []
    for check in checks:
        try:
            check()
        except ArchitectureViolation as exc:
            if not exc.violations:
                raise
            violations.extend(exc.violations)
    return violations


def _arrow(patterns: Sequence[str]) -> str:
    return " -> ".join(patterns)


# --------------------------------------------------------------------------
# layered
# --------------------------------------------------------------------------


def layered(
    layer_names: Sequence[str],
    *,
    root: str | None = None,
    adjacent: bool = False,
    indirect: bool = False,
    name: str = "layered",
    group: str | None = None,
) -> Preset:
    """Rules for a layered architecture, top layer first.

    ``layer_names`` lists the layers from the top (the one nothing else
    imports) to the bottom (the one that imports no other layer). With
    ``root``, each entry is a package inside it: ``layered(["api", "db"],
    root="myapp")`` checks ``myapp.api`` and ``myapp.db``. Without ``root``,
    each entry is a full module pattern, wildcards included.

    Rules:

    - ``<name>-layers-point-down``: a layer never imports a layer above it.
      With ``adjacent=True`` the rule is ``<name>-layers-are-adjacent``
      instead, and a layer may also import only the layer right below it.
      With ``indirect=True``, a lower layer must not reach a higher one
      through modules outside the layers either.
    - ``<name>-no-import-cycles``, with ``root`` only: no import cycle
      anywhere under ``root``.

    ``name`` starts every rule name; ``group`` puts the rules in a group
    (by default, the ``group()`` block the preset is built in, if any).
    """
    if isinstance(layer_names, str):
        raise TypeError(
            f"layered() takes a list of layers, not a string: use [{layer_names!r}]."
        )
    root = _root(root)
    if adjacent and indirect:
        raise ValueError(
            "layered() cannot combine adjacent=True with indirect=True: "
            "adjacency is checked on direct imports only."
        )
    patterns = [
        _qualify(root, layer)
        for layer in _patterns(layer_names, argument="layer_names")
    ]
    if len(patterns) < 2:
        raise ValueError(
            "layered() needs at least two layers, listed from top to bottom."
        )

    preset = _PresetBuilder(name, group)
    if adjacent:

        def layers_are_adjacent() -> None:
            layers(patterns).are_adjacent()

        preset.add(
            "layers-are-adjacent",
            f"Each layer imports only the layer right below it: {_arrow(patterns)}.",
            layers_are_adjacent,
        )
    else:

        def layers_point_down() -> None:
            layers(patterns).are_ordered(indirect=indirect)

        preset.add(
            "layers-point-down",
            f"A layer never imports a layer above it: {_arrow(patterns)}.",
            layers_point_down,
        )

    if root is not None:
        _add_no_cycles(preset, root)
    return preset.build()


# --------------------------------------------------------------------------
# hexagonal
# --------------------------------------------------------------------------


def hexagonal(
    *,
    domain: str,
    application: str,
    adapters: str,
    ports: str | None = None,
    root: str | None = None,
    forbid_external_in_domain: Sequence[str] = (),
    independent_adapters: bool = True,
    name: str = "hexagonal",
    group: str | None = None,
) -> Preset:
    """Rules for a hexagonal (ports and adapters) architecture.

    ``domain``, ``application`` and ``adapters`` name the three rings, and
    ``ports``, when given, the package of interfaces the application
    declares. With ``root``, each is a package inside it; without, each is
    a full module pattern.

    Rules:

    - ``<name>-dependencies-point-inward``: adapters may import the
      application and the domain, the application only the domain; never
      the other way.
    - ``<name>-domain-imports-only-domain``: the domain imports no other
      module of the project.
    - ``<name>-domain-is-framework-free``, when ``forbid_external_in_domain``
      is given: the domain imports none of those packages, such as
      ``["django", "sqlalchemy", "requests"]``.
    - ``<name>-ports-depend-only-on-domain``, when ``ports`` is given: ports
      import only themselves and the domain.
    - ``<name>-adapters-are-independent``, unless
      ``independent_adapters=False``: no module directly inside
      ``adapters`` imports another one; adapters meet through the
      application.
    - ``<name>-no-import-cycles``, with ``root`` only.
    """
    root = _root(root)
    domain_pattern = _qualify(root, _pattern(domain, argument="domain"))
    application_pattern = _qualify(root, _pattern(application, argument="application"))
    adapters_pattern = _qualify(root, _pattern(adapters, argument="adapters"))
    ports_pattern = (
        None if ports is None else _qualify(root, _pattern(ports, argument="ports"))
    )
    forbidden = _patterns(
        forbid_external_in_domain, argument="forbid_external_in_domain"
    )
    rings = [adapters_pattern, application_pattern, domain_pattern]
    if len(set(rings)) != len(rings):
        raise ValueError(
            "hexagonal() needs different packages for domain, application and adapters."
        )

    preset = _PresetBuilder(name, group)

    def dependencies_point_inward() -> None:
        layers(rings).are_ordered()

    preset.add(
        "dependencies-point-inward",
        f"Dependencies point inward: {_arrow(rings)}, never the other way.",
        dependencies_point_inward,
    )

    def domain_imports_only_domain() -> None:
        imports(domain_pattern).must_only_import_from(domain_pattern)

    preset.add(
        "domain-imports-only-domain",
        f"{domain_pattern} imports no other module of the project.",
        domain_imports_only_domain,
    )

    if forbidden:

        def domain_is_framework_free() -> list[Violation]:
            query = imports(domain_pattern)
            return _collect(
                lambda target=target: query.must_not_import(target)
                for target in forbidden
            )

        preset.add(
            "domain-is-framework-free",
            f"{domain_pattern} imports none of: {', '.join(forbidden)}.",
            domain_is_framework_free,
        )

    if ports_pattern is not None:
        port_targets = (ports_pattern, domain_pattern)

        def ports_depend_only_on_domain() -> None:
            imports(ports_pattern).must_only_import_from(*port_targets)

        preset.add(
            "ports-depend-only-on-domain",
            f"{ports_pattern} imports only itself and {domain_pattern}.",
            ports_depend_only_on_domain,
        )

    if independent_adapters:

        def adapters_are_independent() -> None:
            each_adapter = current_project().modules(f"{adapters_pattern}.*")
            if len(each_adapter) > 1:
                independent(each_adapter)

        preset.add(
            "adapters-are-independent",
            f"Modules directly inside {adapters_pattern} never import each other.",
            adapters_are_independent,
        )

    if root is not None:
        _add_no_cycles(preset, root)
    return preset.build()


# --------------------------------------------------------------------------
# django_apps
# --------------------------------------------------------------------------


def django_apps(
    root: str,
    *,
    shared: Sequence[str] = (),
    exclude: Sequence[str] = (),
    name: str = "django-apps",
    group: str | None = None,
) -> Preset:
    """Rules for a Django project whose apps stay out of each other.

    Every package directly inside ``root`` is an app; plain modules there,
    such as ``urls.py`` or ``settings.py``, are not. ``exclude`` lists
    packages inside ``root`` that are not apps either, such as a settings
    package (``"mysite.config"``); they are not checked.

    ``shared`` lists the modules every app may import: a whole app such as
    ``"mysite.core"``, a package outside ``root``, or one part of an app,
    such as ``"mysite.orders.api"`` for the orders app's public interface.

    Rules:

    - ``<name>-are-independent``: a module of one app never imports a
      module of another app, unless the target is shared.
    - ``<name>-shared-does-not-import-apps``, when ``shared`` is given:
      shared code imports no module of an app (other than its own app, for
      shared code inside one), so every app can depend on it.
    - ``<name>-no-import-cycles``: no import cycle anywhere under ``root``.
    """
    if root is None:
        raise TypeError("django_apps() needs root, the package that holds the apps.")
    root = _package(root, argument="root")
    shared_patterns = _patterns(shared, argument="shared")
    excluded = _patterns(exclude, argument="exclude")
    app_prefix = f"{root}."

    def app_of(module: str, apps: set[str]) -> str | None:
        if not module.startswith(app_prefix):
            return None
        app = app_prefix + module[len(app_prefix) :].split(".", 1)[0]
        return app if app in apps else None

    def is_shared(module: str) -> bool:
        return any(matches_pattern(module, pattern) for pattern in shared_patterns)

    def find_apps() -> set[str]:
        project = current_project()
        nodes = list(project.graph.nodes)
        packages = {node.rsplit(".", 1)[0] for node in nodes if "." in node}
        for pattern in (*shared_patterns, *excluded):
            project.modules(pattern)  # records a pattern that matches nothing
        return {
            child
            for child in project.modules(f"{root}.*")
            if child in packages
            and not any(matches_pattern(child, pattern) for pattern in excluded)
        }

    def cross_app_imports(*, from_shared: bool) -> list[Violation]:
        graph = current_project().graph
        apps = find_apps()
        violations: list[Violation] = []
        for source, target in graph.edges:
            check_deadline()
            target_app = app_of(target, apps)
            if target_app is None or is_shared(target):
                continue
            source_app = app_of(source, apps)
            if source_app == target_app or is_shared(source) is not from_shared:
                continue
            if from_shared:
                message = (
                    f"Shared module '{source}' imports '{target}' from app "
                    f"'{target_app}'; shared code must not depend on an app."
                )
            elif source_app is None:
                continue  # project-level code, such as the root URLconf, may wire apps
            else:
                message = (
                    f"App independence violation: '{source}' in app '{source_app}' "
                    f"imports '{target}' from app '{target_app}'."
                )
            for file, line in query_module._edge_violation_locations(
                graph, source, target
            ):
                violations.append(
                    Violation(
                        module=source,
                        file=file,
                        line=line,
                        message=message,
                        target=target,
                    )
                )
        return violations

    preset = _PresetBuilder(name, group)
    shared_note = f" (shared: {', '.join(shared_patterns)})" if shared_patterns else ""

    def are_independent() -> list[Violation]:
        return cross_app_imports(from_shared=False)

    preset.add(
        "are-independent",
        f"Apps in {root} never import another app's modules{shared_note}.",
        are_independent,
    )

    if shared_patterns:

        def shared_does_not_import_apps() -> list[Violation]:
            return cross_app_imports(from_shared=True)

        preset.add(
            "shared-does-not-import-apps",
            f"Shared code ({', '.join(shared_patterns)}) imports no module of an app.",
            shared_does_not_import_apps,
        )

    _add_no_cycles(preset, root)
    return preset.build()


def _add_no_cycles(preset: _PresetBuilder, root: str) -> None:
    def no_import_cycles() -> None:
        no_cycles(root)

    preset.add(
        "no-import-cycles",
        f"No module under {root} imports itself back through a chain of imports.",
        no_import_cycles,
    )

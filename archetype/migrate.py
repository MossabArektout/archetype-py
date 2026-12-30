"""Translate import-linter contracts into an ``architecture.py``.

``archetype migrate import-linter`` reads the configuration import-linter
itself would read, writes a rule for each contract, and comments out what
has no archetype equivalent, with the reason.

Each contract becomes one or more built-in rule calls. A forbidden contract
checks all source and target pairs in a single rule, collecting violations
as it goes. Other contracts with several calls get one rule per call in a
``group()`` named after the contract.

archetype flags an ``Allow`` exception as stale when the call it is attached
to never uses it, so the ignored imports are not copied onto every call:
each call is run once against the project, and keeps only the exceptions it
uses. An ignored import that no call uses today is listed in a comment
instead.
"""

from __future__ import annotations

import configparser
import itertools
import json
import keyword
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx

from archetype.analysis.allow import Allow
from archetype.analysis.models import RuleResult
from archetype.analysis.pattern import (
    find_matching_nodes,
    matches_pattern,
    validate_pattern,
)
from archetype.config import load_check_config
from archetype.infer import run_architecture_source
from archetype.templates import load_graph

# The files import-linter reads, in the order it looks for them: the first
# that holds import-linter configuration is used.
CONFIG_FILES = ("setup.cfg", ".importlinter", "pyproject.toml", "importlinter.toml")

# A layers contract with several modules on one line becomes one layers()
# call per combination of those modules. Past this many, the contract is
# left for a person to translate.
MAX_LAYER_COMBINATIONS = 16

_INI_SECTION = "importlinter"
_INI_CONTRACT_PREFIX = "importlinter:contract:"
_DOCS = "https://archetype-py.com/migrating-from-import-linter/"
_PACKAGE_CYCLES_DOCS = "https://archetype-py.com/custom-checks/#no-cycles-between-packages"
_CUSTOM_CHECKS_DOCS = "https://archetype-py.com/custom-checks/"
_WIDTH = 88
_INDENT = "    "

# The names a migrated file may import, from archetype and from archetype.rules.
_TOP_NAMES = ("Allow", "current_project", "group", "imports")
_RULE_NAMES = ("independent", "layers", "module")

_IGNORED_REASON = "Known violation, carried over from import-linter ignored_imports."
_ALLOWED_REASON = "Part of the design, carried over from import-linter allowed_imports."


class MigrationError(Exception):
    """The import-linter configuration could not be found or read."""


class _Untranslatable(Exception):
    """A contract that has no archetype equivalent; the message says why."""


# --- Reading the configuration -------------------------------------------------


@dataclass(frozen=True)
class Contract:
    """One import-linter contract, with its options as written."""

    name: str
    type: str
    options: dict[str, object]
    id: str | None = None

    def strings(self, *keys: str) -> list[str]:
        """The values of list options ``keys``, in order, without blanks or comments."""
        values: list[str] = []
        for key in keys:
            raw = self.options.get(key)
            if raw is None:
                continue
            items = raw if isinstance(raw, list) else str(raw).splitlines()
            for item in items:
                text = str(item).strip()
                if text and not text.startswith("#"):
                    values.append(text)
        return values

    def flag(self, key: str, default: bool) -> bool:
        """The boolean option ``key``. Raises _Untranslatable when it is not a boolean."""
        return _parse_bool(self.options.get(key), default, f"{key}")


@dataclass(frozen=True)
class ImportLinterConfig:
    """The parts of an import-linter configuration the migration uses."""

    path: Path
    root_packages: list[str]
    exclude_type_checking_imports: bool
    contracts: list[Contract]


def _parse_bool(value: object, default: bool, label: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "false"}:
        return text == "true"
    raise _Untranslatable(f"{label} must be true or false, not {value!r}.")


def _has_config(path: Path) -> bool:
    if path.name == "importlinter.toml":
        return True
    if path.name == "pyproject.toml":
        tool = _read_toml(path).get("tool")
        return isinstance(tool, dict) and "importlinter" in tool
    return _read_ini(path).has_section(_INI_SECTION)


def find_config(project_root: Path) -> Path | None:
    """The file import-linter would read in ``project_root``, or ``None``."""
    for name in CONFIG_FILES:
        path = project_root / name
        if path.is_file() and _has_config(path):
            return path
    return None


def _read_toml(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MigrationError(f"could not read {path.name}: {exc}") from exc


def _read_ini(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        with path.open(encoding="utf-8") as handle:
            parser.read_file(handle)
    except (OSError, UnicodeDecodeError, configparser.Error) as exc:
        raise MigrationError(f"could not read {path.name}: {exc}") from exc
    return parser


def load_config(path: Path) -> ImportLinterConfig:
    """Read the import-linter configuration in ``path``.

    A ``.toml`` file holds it in a ``[tool.importlinter]`` table, like
    ``pyproject.toml``, or at its top level, like ``importlinter.toml``. Any
    other file is read as INI, like ``setup.cfg`` and ``.importlinter``.
    """
    if path.suffix == ".toml":
        return _load_toml_config(path)
    return _load_ini_config(path)


def _load_toml_config(path: Path) -> ImportLinterConfig:
    data: object = _read_toml(path)
    tool = data.get("tool") if isinstance(data, dict) else None
    if isinstance(tool, dict) and "importlinter" in tool:
        data = tool["importlinter"]
    elif path.name == "pyproject.toml":
        raise MigrationError(f"{path.name} has no [tool.importlinter] table.")
    if not isinstance(data, dict):
        raise MigrationError(f"{path.name} does not hold an import-linter configuration.")

    raw_contracts = data.get("contracts", [])
    if not isinstance(raw_contracts, list) or not all(isinstance(c, dict) for c in raw_contracts):
        raise MigrationError(f"{path.name}: contracts must be a list of tables.")
    contracts = [
        Contract(
            name=str(raw.get("name", "")).strip(),
            type=str(raw.get("type", "")).strip(),
            options={key: value for key, value in raw.items() if key not in {"name", "type", "id"}},
            id=str(raw["id"]) if "id" in raw else None,
        )
        for raw in raw_contracts
    ]
    return ImportLinterConfig(
        path=path,
        root_packages=_root_packages(data.get("root_package"), data.get("root_packages")),
        exclude_type_checking_imports=_session_flag(data, path),
        contracts=contracts,
    )


def _load_ini_config(path: Path) -> ImportLinterConfig:
    parser = _read_ini(path)
    if not parser.has_section(_INI_SECTION):
        raise MigrationError(f"{path.name} has no [{_INI_SECTION}] section.")
    session = dict(parser.items(_INI_SECTION))
    contracts = []
    for section in parser.sections():
        if not section.startswith(_INI_CONTRACT_PREFIX):
            continue
        values = dict(parser.items(section))
        contracts.append(
            Contract(
                name=values.pop("name", "").strip(),
                type=values.pop("type", "").strip(),
                options=dict(values),
                id=section[len(_INI_CONTRACT_PREFIX) :],
            )
        )
    return ImportLinterConfig(
        path=path,
        root_packages=_root_packages(session.get("root_package"), session.get("root_packages")),
        exclude_type_checking_imports=_session_flag(session, path),
        contracts=contracts,
    )


def _root_packages(single: object, several: object) -> list[str]:
    return Contract("", "", {"root_package": single, "root_packages": several}).strings(
        "root_package", "root_packages"
    )


def _session_flag(session: Mapping[str, object], path: Path) -> bool:
    try:
        return _parse_bool(
            session.get("exclude_type_checking_imports"), False, "exclude_type_checking_imports"
        )
    except _Untranslatable as exc:
        raise MigrationError(f"{path.name}: {exc}") from exc


# --- The translated rules ------------------------------------------------------

# A rule argument: an expression, or the items of a list literal (rendered
# on one line when it fits, one item per line otherwise).
_Arg = str | list[str]


def _q(text: str) -> str:
    """``text`` as a Python string literal."""
    return json.dumps(text, ensure_ascii=False)


@dataclass(frozen=True)
class _Exemption:
    """An import a contract allows, as an ``Allow`` exception."""

    source: str
    target: str
    reason: str
    # The option it came from, for comments; None for one the migration adds.
    option: str | None = None

    def render(self) -> str:
        return f"Allow({_q(self.source)}, {_q(self.target)}, reason={_q(self.reason)})"

    def allow(self) -> Allow:
        return Allow(self.source, self.target, reason=self.reason)


@dataclass
class _Check:
    """One built-in rule call, such as ``imports("a").must_not_depend_on("b")``."""

    call: str
    subject: list[_Arg]
    method: str | None
    args: list[_Arg]
    kwargs: list[str] = field(default_factory=list)
    candidates: list[_Exemption] = field(default_factory=list)
    # What the call checks, for its rule name when a contract has several calls.
    label: str = ""
    allows: list[_Exemption] = field(default_factory=list)
    name: str = ""
    function: str = ""

    def render(self, allows: Sequence[_Exemption], indent: str = _INDENT) -> str:
        head = self.call
        if self.method is not None:
            subject = ", ".join(_render_arg(arg, indent) for arg in self.subject)
            head = f"{head}({subject}).{self.method}"
        flat = ", ".join([*(_render_arg(arg, indent) for arg in self.args), *self.kwargs])
        line = f"{indent}{head}({flat})"
        if not allows and "\n" not in flat and len(line.rsplit("\n", 1)[-1]) <= _WIDTH:
            return line

        inner = indent + _INDENT
        lines = [f"{indent}{head}("]
        lines += [f"{inner}{_render_arg(arg, inner)}," for arg in self.args]
        lines += [f"{inner}{kwarg}," for kwarg in self.kwargs]
        if allows:
            lines.append(f"{inner}allow=[")
            lines += [f"{inner}{_INDENT}{exemption.render()}," for exemption in allows]
            lines.append(f"{inner}],")
        lines.append(f"{indent})")
        return "\n".join(lines)


def _render_arg(arg: _Arg, indent: str) -> str:
    if isinstance(arg, str):
        return arg
    flat = f"[{', '.join(arg)}]"
    if len(indent) + len(flat) <= _WIDTH:
        return flat
    items = "".join(f"{indent}{_INDENT}{item},\n" for item in arg)
    return f"[\n{items}{indent}]"


@dataclass
class _Rule:
    contract: Contract
    checks: list[_Check]
    notes: list[str] = field(default_factory=list)
    exemptions: list[_Exemption] = field(default_factory=list)
    guidance: str = ""
    name: str = ""
    function: str = ""
    # Imports an exception allows that its import-linter expression did not.
    broader: dict[_Exemption, set[tuple[str, str]]] = field(default_factory=dict)

    @property
    def grouped(self) -> bool:
        return len(self.checks) > 1 and self.contract.type != "forbidden"

    def broader_notes(self) -> list[str]:
        notes = []
        for exemption, imports in self.broader.items():
            examples = ", ".join(f"{source} -> {target}" for source, target in sorted(imports)[:3])
            more = f" and {len(imports) - 3} more" if len(imports) > 3 else ""
            notes.append(
                f"{exemption.render().split(', reason=')[0]}) also allows {examples}{more}, "
                f"which import-linter's {exemption.option} entry "
                f"'{exemption.source} -> {exemption.target}' did not: an archetype pattern "
                "without wildcards also covers the modules beneath it."
            )
        return notes

    def unused(self) -> list[_Exemption]:
        used = {exemption for check in self.checks for exemption in check.allows}
        return [e for e in self.exemptions if e.option is not None and e not in used]


@dataclass
class _Skipped:
    contract: Contract
    reason: str


@dataclass
class Migration:
    """The ``architecture.py`` written from an import-linter configuration."""

    config: ImportLinterConfig
    content: str
    # The names registered by the generated @rule decorators, in order.
    rule_names: list[str]
    # Contracts translated into rules.
    contract_count: int
    # (contract label, why it was not translated)
    skipped: list[tuple[str, str]]
    # (rule name, note), for rules that differ from their contract
    notes: list[tuple[str, str]]
    # Root packages of the configuration with no module in the project.
    missing_root_packages: list[str]
    # Whether import-linter checked imports under `if TYPE_CHECKING:` and
    # archetype, as configured, will not.
    type_checking_differs: bool
    graph: nx.DiGraph
    analysis_root: Path


def contract_label(contract: Contract) -> str:
    """The contract's name and type, for messages."""
    name = contract.name or contract.id or "(unnamed)"
    return f'"{name}" ({contract.type or "no type"})'


# --- Translation ---------------------------------------------------------------


def _package_pattern(expression: str) -> str:
    """An import-linter module expression as an archetype pattern for the same packages.

    import-linter treats each module an expression matches as a package,
    descendants included. An archetype pattern without wildcards already
    covers the modules beneath it, but a wildcard pattern matches only the
    modules it names, so ``myapp.*`` becomes ``myapp.*.**``.
    """
    if "*" in expression and not expression.endswith("**"):
        return f"{expression}.**"
    return expression


def _check_pattern(expression: str, option: str) -> None:
    try:
        validate_pattern(expression)
    except ValueError as exc:
        raise _Untranslatable(f"{option} has an invalid module expression '{expression}'.") from exc


class _Translator:
    def __init__(self, config: ImportLinterConfig, graph: nx.DiGraph) -> None:
        self.config = config
        self.nodes = list(graph.nodes)

    def translate(self, contract: Contract) -> _Rule | _Skipped:
        handlers = {
            "forbidden": self._forbidden,
            "layers": self._layers,
            "independence": self._independence,
            "protected": self._protected,
        }
        try:
            if not contract.type:
                raise _Untranslatable("The contract has no type.")
            handler = handlers.get(contract.type)
            if handler is None:
                raise _Untranslatable(_unsupported_reason(contract.type))
            rule = handler(contract)
        except _Untranslatable as exc:
            return _Skipped(contract, str(exc))
        if not rule.checks:
            return _Skipped(contract, "Nothing in the contract is left to check.")
        rule.guidance = " ".join(str(contract.options.get("broken_contract_guidance") or "").split())
        return rule

    # -- Shared options --

    def _exemptions(self, contract: Contract, *, design: bool = False) -> list[_Exemption]:
        options: tuple[str, ...]
        if design:
            options, reason = ("allowed_imports",), _ALLOWED_REASON
        else:
            options, reason = ("ignored_imports", "ignore_imports"), _IGNORED_REASON
        exemptions: list[_Exemption] = []
        for option in options:
            for expression in contract.strings(option):
                parts = [part.strip() for part in expression.split("->")]
                if len(parts) != 2 or not all(parts):
                    raise _Untranslatable(
                        f"{option} entry '{expression}' is not in the form 'importer -> imported'."
                    )
                for part in parts:
                    _check_pattern(part, option)
                exemption = _Exemption(parts[0], parts[1], reason, option)
                if exemption not in exemptions:
                    exemptions.append(exemption)
        return exemptions

    def _is_external(self, expression: str) -> bool:
        roots = self.config.root_packages
        if not roots:
            return False
        return not any(
            expression == root or expression.startswith(f"{root}.") or root.startswith(f"{expression}.")
            for root in roots
        )

    # -- Contract types --

    def _forbidden(self, contract: Contract) -> _Rule:
        sources = contract.strings("source_modules")
        forbidden = contract.strings("forbidden_modules")
        if not sources or not forbidden:
            raise _Untranslatable("A forbidden contract needs source_modules and forbidden_modules.")
        for expression in sources:
            _check_pattern(expression, "source_modules")
        for expression in forbidden:
            _check_pattern(expression, "forbidden_modules")
        as_packages = contract.flag("as_packages", True)
        method = (
            "must_not_import"
            if contract.flag("allow_indirect_imports", False)
            else "must_not_depend_on"
        )
        exemptions = self._exemptions(contract) + self._exemptions(contract, design=True)
        notes: list[str] = []
        if not as_packages and any("*" not in expression for expression in sources + forbidden):
            notes.append(
                "import-linter checked only the modules listed (as_packages = false); "
                "an archetype pattern without wildcards also covers the modules beneath it."
            )

        checks = []
        for source, target in itertools.product(sources, forbidden):
            if source == target:
                # import-linter never checks a module against itself.
                continue
            source_pattern = _package_pattern(source) if as_packages else source
            target_pattern = _package_pattern(target) if as_packages else target
            candidates = list(exemptions)
            if as_packages:
                candidates += _overlap_exemptions(source, target, source_pattern, target_pattern)
            checks.append(
                _Check(
                    "imports",
                    [_q(source_pattern)],
                    method,
                    [_q(target_pattern)],
                    candidates=candidates,
                )
            )
        return _Rule(contract, checks, notes, exemptions)

    def _layers(self, contract: Contract) -> _Rule:
        lines = [_parse_layer_line(line) for line in contract.strings("layers")]
        if not lines:
            raise _Untranslatable("A layers contract needs layers.")
        if not contract.strings("containers"):
            external = [name for items, _ in lines for name, _ in items if self._is_external(name)]
            if external:
                raise _Untranslatable(
                    f"Its layers include third-party packages ({', '.join(external)}); "
                    "archetype layers check only your own modules."
                )
        exemptions = self._exemptions(contract)
        notes: list[str] = []
        if contract.flag("exhaustive", False):
            notes.append(
                "exhaustive = true has no archetype equivalent: a module added next to "
                "the layers is not reported."
            )

        containers: list[str | None] = []
        for container in contract.strings("containers"):
            _check_pattern(container, "containers")
            if "*" not in container:
                containers.append(container)
                continue
            matched = sorted(find_matching_nodes(container, self.nodes))
            if matched:
                containers.extend(matched)
                notes.append(
                    f"The containers {container} are listed one by one, as they are today: "
                    "add a new one here to check it too."
                )
            else:
                notes.append(f"The containers {container} match no module today.")
        if not contract.strings("containers"):
            containers.append(None)
        elif not containers:
            raise _Untranslatable("Its containers match no module in the project.")

        checks: list[_Check] = []
        for parent in containers:
            layer_lines = []
            for items, independent in lines:
                present = [
                    f"{parent}.{name}" if parent else name
                    for name, optional in items
                    if not optional
                    or find_matching_nodes(f"{parent}.{name}" if parent else name, self.nodes)
                ]
                if present:
                    layer_lines.append((present, independent))
            combinations = list(itertools.product(*(items for items, _ in layer_lines)))
            if len(combinations) > MAX_LAYER_COMBINATIONS:
                raise _Untranslatable(
                    f"Its layers with several modules make {len(combinations)} combinations "
                    f"of layers; the migration writes at most {MAX_LAYER_COMBINATIONS}."
                )
            if len(layer_lines) > 1:
                checks += [
                    _Check(
                        "layers",
                        [[_q(name) for name in combination]],
                        "are_ordered",
                        [],
                        ["indirect=True"],
                        candidates=list(exemptions),
                        label=f"layers {' > '.join(combination)}",
                    )
                    for combination in combinations
                ]
            checks += [
                _Check(
                    "independent",
                    [],
                    None,
                    [[_q(name) for name in items]],
                    ["indirect=True"],
                    candidates=list(exemptions),
                    label=f"{' | '.join(items)} are independent",
                )
                for items, independent in layer_lines
                if independent and len(items) > 1
            ]
        if any(len(items) > 1 for items, _ in lines):
            notes.append(
                "A layer with several modules is checked once per module, so an import "
                "between two other layers can be reported more than once."
            )
        return _Rule(contract, checks, notes, exemptions)

    def _independence(self, contract: Contract) -> _Rule:
        modules = contract.strings("modules")
        for expression in modules:
            _check_pattern(expression, "modules")
        if len(modules) < 2 and not any("*" in expression for expression in modules):
            raise _Untranslatable("An independence contract needs at least two modules.")
        external = [expression for expression in modules if self._is_external(expression)]
        if external:
            raise _Untranslatable(
                f"Its modules include third-party packages ({', '.join(external)}); "
                "independent() checks only your own modules."
            )
        # A wildcard names several modules, each independent of the others,
        # so it is expanded when the rule runs.
        items = [
            f"*current_project().modules({_q(expression)})" if "*" in expression else _q(expression)
            for expression in modules
        ]
        exemptions = self._exemptions(contract)
        check = _Check(
            "independent", [], None, [items], ["indirect=True"], candidates=list(exemptions)
        )
        return _Rule(contract, [check], [], exemptions)

    def _protected(self, contract: Contract) -> _Rule:
        protected = contract.strings("protected_modules")
        importers = contract.strings("allowed_importers")
        if not protected:
            raise _Untranslatable("A protected contract needs protected_modules.")
        for expression in protected:
            _check_pattern(expression, "protected_modules")
        for expression in importers:
            _check_pattern(expression, "allowed_importers")
        as_packages = contract.flag("as_packages", True)
        exemptions = self._exemptions(contract)
        notes: list[str] = []
        if not as_packages and any("*" not in expression for expression in protected):
            notes.append(
                "import-linter checked only the modules listed (as_packages = false); "
                "an archetype pattern without wildcards also covers the modules beneath it."
            )
        external = [expression for expression in protected if self._is_external(expression)]
        if external:
            if len(external) == len(protected):
                raise _Untranslatable(
                    f"It protects third-party packages ({', '.join(external)}); "
                    "module().only_imported_within() checks only your own modules."
                )
            notes.append(
                f"Not translated: {', '.join(external)} is a third-party package, and "
                "module().only_imported_within() checks only your own modules."
            )

        parents = [_q(_package_pattern(expression)) for expression in importers]
        checks = []
        for expression in protected:
            if expression in external:
                continue
            pattern = _q(_package_pattern(expression) if as_packages else expression)
            checks.append(
                _Check(
                    "module",
                    [pattern],
                    "only_imported_within",
                    # Without allowed importers, nothing outside may import it.
                    list(parents) or [pattern],
                    candidates=list(exemptions),
                    label=f"{expression} is protected",
                )
            )
        return _Rule(contract, checks, notes, exemptions)


def _unsupported_reason(contract_type: str) -> str:
    if contract_type == "acyclic_siblings":
        return (
            "archetype has no built-in check for cycles between sibling packages "
            "(no_cycles() checks modules). The cookbook has one to adapt: "
            f"{_PACKAGE_CYCLES_DOCS}"
        )
    if contract_type == "private_modules":
        return (
            "archetype has no built-in check for underscore-prefixed modules. Protect "
            "each one with module(...).only_imported_within(parent), or write a "
            f"custom check: {_CUSTOM_CHECKS_DOCS}"
        )
    return (
        f"'{contract_type}' is not a built-in import-linter contract type. "
        f"Rewrite it as a custom check: {_CUSTOM_CHECKS_DOCS}"
    )


def _parse_layer_line(line: str) -> tuple[list[tuple[str, bool]], bool]:
    """A ``layers`` entry as ``([(name, optional), ...], independent)``."""
    if "|" in line and ":" in line:
        raise _Untranslatable(f"Layer '{line}' mixes '|' and ':'.")
    separator = "|" if "|" in line else ":"
    line_optional = line.startswith("(") and line.endswith(")") and len(line.split(separator)) > 1
    body = line[1:-1] if line_optional else line
    items = []
    for raw in body.split(separator):
        name = raw.strip()
        optional = line_optional or (name.startswith("(") and name.endswith(")"))
        name = name.strip("()").strip()
        if not name:
            raise _Untranslatable(f"Layer '{line}' has an empty module name.")
        if "*" in name:
            raise _Untranslatable(f"Layer '{line}' uses a wildcard, which layers do not support.")
        _check_pattern(name, "layers")
        items.append((name, optional))
    return items, separator == "|"


def _overlap_exemptions(
    source: str, target: str, source_pattern: str, target_pattern: str
) -> list[_Exemption]:
    """Imports inside a package that is both a source and a forbidden package.

    import-linter allows them; an archetype pattern for the outer package
    would report them, so the migration allows them with an exception.
    """
    exemptions = []
    for inner, outer_pattern in ((source, target_pattern), (target, source_pattern)):
        if "*" not in inner and matches_pattern(inner, outer_pattern):
            exemptions.append(
                _Exemption(
                    inner,
                    inner,
                    f"Imports within {inner}: import-linter allows them, because "
                    "source and forbidden packages overlap.",
                )
            )
    return exemptions


# --- Keeping only the exceptions each call uses --------------------------------


def _matches_exactly(module: str, expression: str) -> bool:
    """Whether import-linter's ``ignored_imports`` expression matches ``module``.

    There, an expression names modules, not packages: without wildcards it
    matches only that module, where an archetype pattern also matches the
    modules beneath it.
    """
    return module == expression if "*" not in expression else matches_pattern(module, expression)


def _keep_used_exemptions(
    rules: list[_Rule], graph: nx.DiGraph, *, analysis_root: Path, project_root: Path
) -> None:
    """Set each check's ``allows`` to the candidates it uses on today's code.

    Also notes, on the rule, the imports an exception allows that the
    import-linter expression it came from did not match.
    """
    owner: dict[int, _Rule] = {}
    probes: dict[str, _Check] = {}
    source_lines = [
        "from archetype import Allow, current_project, imports, rule",
        "from archetype.rules import independent, layers, module",
    ]
    for rule in rules:
        for check in rule.checks:
            if not check.candidates:
                continue
            index = len(probes)
            probes[f"probe-{index}"] = check
            owner[id(check)] = rule
            source_lines += [
                f'@rule("probe-{index}")',
                f"def _probe_{index}() -> None:",
                check.render(check.candidates),
            ]
    if not probes:
        return

    results = run_architecture_source(
        "\n".join(source_lines) + "\n",
        graph,
        analysis_root=analysis_root,
        project_root=project_root,
    )
    for result in results:
        check = probes[result.name]
        if result.error is not None:
            # The call itself fails; keep every exception rather than guess.
            check.allows = list(check.candidates)
            continue
        allows = [candidate.allow() for candidate in check.candidates]
        used: set[int] = set()
        rule = owner[id(check)]
        for allowed in result.allowed_imports:
            for index, allow in enumerate(allows):
                if not allow.matches(allowed.module, allowed.target):
                    continue
                used.add(index)
                candidate = check.candidates[index]
                if candidate.option is not None and not (
                    _matches_exactly(allowed.module, candidate.source)
                    and _matches_exactly(allowed.target, candidate.target)
                ):
                    rule.broader.setdefault(candidate, set()).add((allowed.module, allowed.target))
                break
        check.allows = [c for index, c in enumerate(check.candidates) if index in used]


# --- Rendering -----------------------------------------------------------------


def _imports_for(body: str) -> str:
    """The import lines for the archetype names ``body`` uses."""
    code = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith("#"))

    def used(name: str) -> bool:
        return re.search(rf"(?<![\w.]){name}\(", code) is not None

    top = [name for name in _TOP_NAMES if used(name)]
    if re.search(r"^ +except ArchitectureViolation as ", code, re.MULTILINE):
        top = sorted([*top, "ArchitectureViolation", "Violation"])
    rules = [name for name in _RULE_NAMES if used(name)]
    lines = [f"from archetype import {', '.join([*top, 'rule'])}"]
    if rules:
        lines.append(f"from archetype.rules import {', '.join(rules)}")
    return "\n".join(lines)


def _comment(text: str, indent: str = "") -> list[str]:
    lines = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        line = f"{indent}#"
        for word in words:
            if len(line) + 1 + len(word) > _WIDTH and line != f"{indent}#":
                lines.append(line)
                line = f"{indent}#"
            line += f" {word}"
        lines.append(line)
    return lines


def _function_name(name: str, taken: set[str]) -> str:
    base = re.sub(r"\W+", "_", name.lower(), flags=re.ASCII).strip("_") or "contract"
    if base[0].isdigit() or keyword.iskeyword(base):
        base = f"contract_{base}"
    candidate, number = base, 2
    while candidate in taken:
        candidate, number = f"{base}_{number}", number + 1
    taken.add(candidate)
    return candidate


def _rule_name(contract: Contract, taken: set[str]) -> str:
    return _unique(" ".join(contract.name.split()) or contract.id or f"{contract.type} contract", taken)


def _unique(base: str, taken: set[str]) -> str:
    candidate, number = base, 2
    while candidate in taken:
        candidate, number = f"{base} ({number})", number + 1
    taken.add(candidate)
    return candidate


def _render_forbidden(rule: _Rule) -> list[str]:
    """Loop over the pairs and keep the exceptions found by each pair's probe."""
    sources = rule.contract.strings("source_modules")
    targets = rule.contract.strings("forbidden_modules")
    lines = [f"def {rule.function}() -> list[Violation]:"]
    # Keep the original names for the self-pair test. Two different wildcard
    # expressions, such as a.* and a.*.**, can expand to the same pattern.
    expanded: dict[str, str] = {}
    if rule.contract.flag("as_packages", True):
        for name in sources + targets:
            pattern = _package_pattern(name)
            if pattern != name:
                expanded[name] = pattern
    if expanded:
        lines.append("    patterns = {")
        lines += [f"        {_q(name)}: {_q(pattern)}," for name, pattern in expanded.items()]
        lines.append("    }")
    allowed = {
        f"({check.subject[0]}, {check.args[0]})": check.allows
        for check in rule.checks
        if check.allows
    }
    if allowed:
        lines.append("    exceptions = {")
        for pair, exemptions in allowed.items():
            lines.append(f"        {pair}: [")
            lines += [f"            {exemption.render()}," for exemption in exemptions]
            lines.append("        ],")
        lines.append("    }")
    source, target = ("source_name", "target_name") if expanded else ("source", "target")
    lines += [
        f"    sources = {_render_arg([_q(s) for s in sources], _INDENT)}",
        f"    targets = {_render_arg([_q(t) for t in targets], _INDENT)}",
        "    violations = []",
        f"    for {source} in sources:",
        f"        for {target} in targets:",
        f"            if {source} == {target}:",
        "                continue",
    ]
    if expanded:
        lines += [
            "            source = patterns.get(source_name, source_name)",
            "            target = patterns.get(target_name, target_name)",
        ]
    lines.append("            try:")
    call = _Check("imports", ["source"], rule.checks[0].method, ["target"])
    if allowed:
        call.kwargs.append("allow=exceptions.get((source, target))")
    lines += [
        call.render([], 4 * _INDENT),
        "            except ArchitectureViolation as exc:",
        "                violations.extend(exc.violations)",
        "    return violations",
    ]
    return lines


def _render_rule(rule: _Rule) -> str:
    """Render the contract as a single rule or a group of rules."""
    lines: list[str] = []
    if rule.guidance:
        lines += _comment(f"When this rule fails: {rule.guidance}")
    for note in [*rule.notes, *rule.broader_notes()]:
        lines += _comment(note)
    unused = rule.unused()
    if unused:
        lines += _comment("Not carried over: no import this rule reports matches these today.")
        lines += [
            f"#   {exemption.source} -> {exemption.target}  ({exemption.option})"
            for exemption in unused
        ]
    if not rule.grouped:
        lines.append(f"@rule({_q(rule.name)})")
        if len(rule.checks) == 1:
            [check] = rule.checks
            lines += [f"def {rule.function}() -> None:", check.render(check.allows)]
        else:
            lines += _render_forbidden(rule)
        return "\n".join(lines)

    lines.append(f"with group({_q(rule.name)}):")
    for index, check in enumerate(rule.checks):
        if index:
            lines.append("")
        lines += [
            f"    @rule({_q(check.name)})",
            f"    def {check.function}() -> None:",
            check.render(check.allows, 2 * _INDENT),
        ]
    return "\n".join(lines)


def _render_skipped(skipped: _Skipped) -> str:
    contract = skipped.contract
    lines = _comment(f"Not translated: import-linter contract {contract_label(contract)}.")
    lines += _comment(skipped.reason)
    if contract.options:
        lines.append("#")
        for key, value in contract.options.items():
            values = value if isinstance(value, list) else str(value).strip().splitlines()
            if len(values) == 1:
                lines.append(f"#   {key} = {str(values[0]).strip()}")
                continue
            lines.append(f"#   {key} =")
            lines += [f"#       {str(item).strip()}" for item in values if str(item).strip()]
    return "\n".join(lines)


def _render(config: ImportLinterConfig, items: list[_Rule | _Skipped], type_checking_differs: bool) -> str:
    blocks = [
        _render_rule(item) if isinstance(item, _Rule) else _render_skipped(item) for item in items
    ]
    body = "\n\n\n".join(blocks)
    header = [
        f'"""Architecture rules translated from the import-linter contracts in {config.path.name}.',
        "",
        "Written by `archetype migrate import-linter`: each rule is named after the",
        "contract it replaces. Run `archetype check` to enforce them. What differs",
        f"from import-linter: {_DOCS}",
        '"""',
        "",
    ]
    if type_checking_differs:
        header += _comment(
            "import-linter also checked imports under `if TYPE_CHECKING:`; archetype "
            "skips them unless include_type_checking_imports = true is set in "
            "archetype.toml or [tool.archetype]."
        )
        header.append("")
    header.append(_imports_for(body))
    return "\n".join(header) + "\n\n\n" + body + "\n"


# --- Entry point ---------------------------------------------------------------


def migrate_import_linter(project_root: Path, config_path: Path | None = None) -> Migration:
    """Translate the import-linter configuration of ``project_root`` into rules.

    Reads ``config_path``, or else the file import-linter itself would read
    (see :data:`CONFIG_FILES`). Raises :class:`MigrationError` when there is
    no configuration, it cannot be read, it has no contracts, or the project
    has no Python modules to check the rules against.
    """
    root = project_root.resolve()
    if config_path is None:
        config_path = find_config(root)
        if config_path is None:
            raise MigrationError(
                f"no import-linter configuration found in {project_root}. "
                f"Looked in {', '.join(CONFIG_FILES)}; pass another file with --config."
            )
    config = load_config(config_path)
    if not config.contracts:
        raise MigrationError(f"{config.path.name} defines no import-linter contracts.")

    graph, analysis_root = load_graph(root)
    if not graph.number_of_nodes():
        raise MigrationError(
            f"no Python modules found in {project_root}. Run this from the project root, "
            "or pass the path to it."
        )

    translator = _Translator(config, graph)
    items = [translator.translate(contract) for contract in config.contracts]
    rules = [item for item in items if isinstance(item, _Rule)]
    rule_names: set[str] = set()
    emitted_names: list[str] = []
    # Avoid shadowing imports or the list built-in used in return annotations.
    functions = {*_TOP_NAMES, *_RULE_NAMES, "rule", "list"}
    for rule in rules:
        rule.name = _rule_name(rule.contract, rule_names)
        if not rule.grouped:
            rule.function = _function_name(rule.name, functions)
            emitted_names.append(rule.name)
            continue
        for check in rule.checks:
            check.name = _unique(f"{rule.name}: {check.label}", rule_names)
            check.function = _function_name(check.name, functions)
            emitted_names.append(check.name)
    _keep_used_exemptions(rules, graph, analysis_root=analysis_root, project_root=root)

    nodes = list(graph.nodes)
    type_checking_differs = (
        not config.exclude_type_checking_imports
        and not load_check_config(root).include_type_checking_imports
    )
    return Migration(
        config=config,
        content=_render(config, items, type_checking_differs),
        rule_names=emitted_names,
        contract_count=len(rules),
        skipped=[
            (contract_label(item.contract), item.reason)
            for item in items
            if isinstance(item, _Skipped)
        ],
        notes=[
            (rule.name, note) for rule in rules for note in [*rule.notes, *rule.broader_notes()]
        ],
        missing_root_packages=[
            package for package in config.root_packages if not find_matching_nodes(package, nodes)
        ],
        type_checking_differs=type_checking_differs,
        graph=graph,
        analysis_root=analysis_root,
    )


def check_migration(migration: Migration, project_root: Path) -> list[RuleResult]:
    """Run the migrated rules once against the project and return their results."""
    return run_architecture_source(
        migration.content,
        migration.graph,
        analysis_root=migration.analysis_root,
        project_root=project_root.resolve(),
    )

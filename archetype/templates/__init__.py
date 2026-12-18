"""Curated rule sets that ``archetype add`` installs into ``architecture.py``.

Each template is a ``.tmpl`` file in this package: ordinary ``architecture.py``
source written for a package called ``myapp``. Installing one renames
``myapp`` to the project's package and appends the rules to
``architecture.py`` between two marker comments, so the block can be found
again to report it as installed or to replace it with ``--force``. Rules
outside the block are never touched.

A quoted pattern on a line of its own, such as::

    "myapp.*.selectors.**",

is optional: when it matches nothing in the project, it is commented out on
install, so a project without selectors gets no "matched 0 modules" warning.
"""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import networkx as nx

from archetype.analysis.imports import build_import_graph, without_type_checking_imports
from archetype.analysis.models import RuleResult
from archetype.analysis.path_filters import normalize_exclude_patterns
from archetype.analysis.pattern import find_matching_nodes
from archetype.config import load_check_config
from archetype.dsl.query import _external_names, _names_external_package
from archetype.infer import run_architecture_source
from archetype.init import detect_project_structure

PLACEHOLDER_PACKAGE = "myapp"
ARCHITECTURE_FILE = "architecture.py"
NEW_FILE_HEADER = '"""Architecture rules for this project. Run `archetype check` to enforce them."""\n'
MISSING_MARK = "# not in this project yet"

_PACKAGE_NAME = re.compile(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)*$")
_OPTIONAL_PATTERN_LINE = re.compile(r'^(?P<indent>[ \t]*)"(?P<pattern>[^"\n]+)",[ \t]*$', re.MULTILINE)


@dataclass(frozen=True)
class Template:
    """One installable rule set."""

    name: str
    summary: str
    filename: str
    aliases: tuple[str, ...] = ()

    @property
    def source(self) -> str:
        """The template's rules, written for the placeholder package ``myapp``."""
        return resources.files(__name__).joinpath(self.filename).read_text(encoding="utf-8")

    def rules(self) -> list[TemplateRule]:
        """The rules this template adds, in file order."""
        return defined_rules(self.source)


@dataclass(frozen=True)
class TemplateRule:
    name: str
    description: str


TEMPLATES: tuple[Template, ...] = (
    Template(
        "django-best-practices",
        "Django apps: urls, views, services, selectors, models in order; "
        "HTTP-free business logic; private app internals.",
        "django.tmpl",
        aliases=("django",),
    ),
    Template(
        "fastapi-best-practices",
        "FastAPI: routers go through services; services stay free of FastAPI; "
        "plain schemas and domain.",
        "fastapi.tmpl",
        aliases=("fastapi",),
    ),
    Template(
        "flask-best-practices",
        "Flask: route handlers go through services; services work outside a "
        "request; blueprints stay apart.",
        "flask.tmpl",
        aliases=("flask",),
    ),
    Template(
        "celery-best-practices",
        "Celery: tasks delegate to services, lower layers never enqueue tasks, "
        "only tasks import celery.",
        "celery.tmpl",
        aliases=("celery",),
    ),
    Template(
        "layered-architecture",
        "Layered: api, services, repositories, db and domain, each importing "
        "only the layers below it.",
        "layered.tmpl",
        aliases=("layered",),
    ),
    Template(
        "hexagonal-architecture",
        "Ports and adapters: a framework-free domain, use cases that depend on "
        "ports, independent adapters.",
        "hexagonal.tmpl",
        aliases=("hexagonal", "ports-and-adapters"),
    ),
    Template(
        "clean-architecture",
        "Clean architecture: frameworks, interface adapters, use cases and "
        "entities, with dependencies pointing inward.",
        "clean.tmpl",
        aliases=("clean",),
    ),
)


class TemplateError(Exception):
    """A template could not be found, rendered or installed."""


class UnknownTemplateError(TemplateError):
    def __init__(self, name: str) -> None:
        self.name = name
        self.suggestions = difflib.get_close_matches(name, _all_names(), n=3, cutoff=0.5)
        message = f"unknown template '{name}'."
        if self.suggestions:
            message += f" Did you mean: {', '.join(self.suggestions)}?"
        super().__init__(message)


class TemplateAlreadyInstalledError(TemplateError):
    """The template's block is already in architecture.py."""


class RuleNameConflictError(TemplateError):
    """architecture.py already defines a rule or function the template defines."""

    def __init__(self, names: list[str]) -> None:
        self.names = names
        super().__init__(
            f"architecture.py already defines {', '.join(names)}. "
            "Rename or remove those first, or preview the rules with --dry-run "
            "and copy the ones you want."
        )


class InvalidArchitectureFileError(TemplateError):
    """The existing architecture.py could not be parsed."""


def _all_names() -> list[str]:
    return [name for template in TEMPLATES for name in (template.name, *template.aliases)]


def get_template(name: str) -> Template:
    """Return the template called ``name`` (or one of its aliases)."""
    lowered = name.strip().lower()
    for template in TEMPLATES:
        if lowered == template.name or lowered in template.aliases:
            return template
    raise UnknownTemplateError(name)


def defined_rules(source: str) -> list[TemplateRule]:
    """Rules registered with ``@rule("name")`` in ``source``, with their docstrings."""
    found: list[tuple[int, TemplateRule]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            name = _rule_name(decorator)
            if name is not None:
                docstring = (ast.get_docstring(node) or "").strip()
                summary = docstring.splitlines()[0] if docstring else ""
                found.append((node.lineno, TemplateRule(name, summary)))
    return [rule for _, rule in sorted(found, key=lambda item: item[0])]


def _rule_name(decorator: ast.expr) -> str | None:
    if not isinstance(decorator, ast.Call):
        return None
    func = decorator.func
    called = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
    if called != "rule" or not decorator.args:
        return None
    first = decorator.args[0]
    return first.value if isinstance(first, ast.Constant) and isinstance(first.value, str) else None


def _top_level_functions(tree: ast.Module) -> set[str]:
    """Names of functions defined at module level, including inside ``with group(...)``."""
    names: set[str] = set()
    pending: list[ast.stmt] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, (ast.With, ast.If, ast.Try)):
            pending.extend(node.body)
    return names


@dataclass
class RenderedTemplate:
    """A template written for one package, ready to install."""

    template: Template
    package: str
    content: str
    commented_out: list[str] = field(default_factory=list)

    @property
    def block(self) -> str:
        """The content between this template's marker comments."""
        lines = [
            begin_marker(self.template.name),
            f"# Added by `archetype add {self.template.name}`. Edit these rules freely;",
            f"# `archetype add {self.template.name} --force` replaces this block.",
        ]
        if self.commented_out:
            lines += [
                f'# Lines marked "{MISSING_MARK[2:]}" match no module today:',
                "# uncomment them once those modules exist.",
            ]
        lines += [self.content.rstrip("\n"), end_marker(self.template.name)]
        return "\n".join(lines) + "\n"


def begin_marker(name: str) -> str:
    return f"# >>> archetype add {name} >>>"


def end_marker(name: str) -> str:
    return f"# <<< archetype add {name} <<<"


def _block_regex(name: str) -> re.Pattern[str]:
    return re.compile(
        rf"^{re.escape(begin_marker(name))}[ \t]*\n.*?^{re.escape(end_marker(name))}[ \t]*\n?",
        re.MULTILINE | re.DOTALL,
    )


def installed_templates(text: str) -> list[str]:
    """Names of the templates whose blocks appear in ``text``."""
    return [template.name for template in TEMPLATES if _block_regex(template.name).search(text)]


def validate_package_name(package: str) -> None:
    if not _PACKAGE_NAME.match(package):
        raise TemplateError(
            f"'{package}' is not a valid package name. Pass the importable name, "
            "such as myapp or mycompany.myapp."
        )


def detect_package(project_root: Path) -> str | None:
    """The project's main package, as ``archetype init`` detects it."""
    package = detect_project_structure(project_root).get("top_level_package")
    return package if isinstance(package, str) else None


def load_graph(project_root: Path) -> tuple[nx.DiGraph[str], Path]:
    """Build the import graph the way ``archetype check`` sees it, and its analysis root."""
    root = project_root.resolve()
    analysis_root = root / "src" if detect_project_structure(root).get("layout") == "src" else root
    config = load_check_config(root)
    graph = build_import_graph(
        analysis_root, exclude_patterns=normalize_exclude_patterns(config.exclude_patterns)
    )
    if not config.include_type_checking_imports:
        graph = without_type_checking_imports(graph)
    return graph, analysis_root


def render_template(
    template: Template,
    package: str,
    graph: nx.DiGraph[str] | None = None,
) -> RenderedTemplate:
    """Write ``template`` for ``package``.

    With a ``graph``, optional patterns that match nothing in it are
    commented out (see the module docstring). Without one, every rule is kept.
    """
    validate_package_name(package)
    content = re.sub(rf"\b{PLACEHOLDER_PACKAGE}\b", package, template.source)
    rendered = RenderedTemplate(template=template, package=package, content=content)
    if graph is None:
        return rendered

    nodes = list(graph.nodes)
    external_names = _external_names(graph)

    def exists(pattern: str) -> bool:
        if find_matching_nodes(pattern, nodes):
            return True
        if pattern.split(".", 1)[0] == package.split(".", 1)[0]:
            return False
        return _names_external_package(pattern, graph, external_names)

    def comment_out(match: re.Match[str]) -> str:
        pattern = match.group("pattern")
        if exists(pattern):
            return match.group(0)
        if pattern not in rendered.commented_out:
            rendered.commented_out.append(pattern)
        return f'{match.group("indent")}# "{pattern}",  {MISSING_MARK}'

    rendered.content = _OPTIONAL_PATTERN_LINE.sub(comment_out, content)
    return rendered


def check_rendered(
    rendered: RenderedTemplate,
    graph: nx.DiGraph[str],
    *,
    analysis_root: Path,
    project_root: Path,
) -> list[RuleResult]:
    """Run the rendered rules against ``graph`` in isolation and return their results."""
    return run_architecture_source(
        rendered.content, graph, analysis_root=analysis_root, project_root=project_root
    )


def _read(path: Path) -> tuple[str, str]:
    """Return ``path``'s text with ``\\n`` line endings, and the newline it uses."""
    with path.open(encoding="utf-8", newline="") as handle:
        raw = handle.read()
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline


def _write(path: Path, text: str, newline: str) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text.replace("\n", newline))


def install(architecture_file: Path, rendered: RenderedTemplate, *, force: bool = False) -> str:
    """Add ``rendered`` to ``architecture_file`` and return what happened.

    Returns ``"created"`` when the file did not exist, ``"appended"`` when the
    rules were added after the existing ones, or ``"replaced"`` when ``force``
    swapped an installed block for a fresh one. Raises
    :class:`TemplateAlreadyInstalledError` when the template is installed and
    ``force`` is not set, and :class:`RuleNameConflictError` when the file
    already defines one of the template's rule or function names. The file is
    left unchanged whenever an error is raised.
    """
    name = rendered.template.name
    if not architecture_file.exists():
        _write(architecture_file, f"{NEW_FILE_HEADER}\n{rendered.block}", "\n")
        return "created"

    text, newline = _read(architecture_file)
    block_regex = _block_regex(name)
    installed = block_regex.search(text) is not None
    if installed and not force:
        raise TemplateAlreadyInstalledError(
            f"{name} is already installed in {ARCHITECTURE_FILE}. "
            "Use --force to replace its block with a fresh copy."
        )

    remaining = block_regex.sub("", text) if installed else text
    _ensure_no_conflicts(remaining, rendered.content)

    if installed:
        updated = block_regex.sub(lambda _: rendered.block, text, count=1)
        status = "replaced"
    else:
        existing = text.rstrip()
        updated = f"{existing}\n\n\n{rendered.block}" if existing else rendered.block
        status = "appended"
    _write(architecture_file, updated, newline)
    return status


def _ensure_no_conflicts(existing: str, content: str) -> None:
    try:
        tree = ast.parse(existing)
    except SyntaxError as exc:
        raise InvalidArchitectureFileError(
            f"{ARCHITECTURE_FILE} has a syntax error on line {exc.lineno}; fix it before adding rules."
        ) from exc
    new_tree = ast.parse(content)
    existing_rules = {rule.name for rule in defined_rules(existing)}
    conflicts = sorted(
        {f"rule '{rule.name}'" for rule in defined_rules(content) if rule.name in existing_rules}
        | {
            f"function '{name}'"
            for name in _top_level_functions(new_tree) & _top_level_functions(tree)
        }
    )
    if conflicts:
        raise RuleNameConflictError(conflicts)

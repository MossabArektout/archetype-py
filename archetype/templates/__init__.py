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
A rule left with nothing to check is commented out whole: it would pass
without checking anything.
"""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import networkx as nx

from archetype.analysis.coverage import require_scope_coverage
from archetype.analysis.imports import build_import_graph, without_type_checking_imports
from archetype.analysis.models import RuleResult
from archetype.analysis.path_filters import normalize_exclude_patterns
from archetype.analysis.pattern import find_matching_nodes
from archetype.config import load_check_config
from archetype.dsl.query import _external_names, _names_external_package
from archetype.infer import run_architecture_source
from archetype.init import (
    detect_project_structure,
    is_settings_package,
    looks_like_django_app,
    package_candidates,
)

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
    # For a rule written as code instead of a list of patterns: its name, and
    # the patterns of the modules it looks for. When none of them matches, the
    # rule has nothing to check and is commented out on install.
    needs: tuple[tuple[str, tuple[str, ...]], ...] = ()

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
        needs=(
            (
                "django-apps-do-not-reach-into-other-apps",
                (
                    "myapp.*.views.**",
                    "myapp.*.apis.**",
                    "myapp.*.urls.**",
                    "myapp.*.admin.**",
                    "myapp.*.migrations.**",
                    "myapp.*.management.**",
                    "myapp.*.tests.**",
                ),
            ),
        ),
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
    commented_out_rules: list[str] = field(default_factory=list)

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
        if self.commented_out_rules:
            lines += [
                "# A rule commented out whole has nothing to check today: uncomment it",
                "# together with its patterns.",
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


class AmbiguousPackageError(TemplateError):
    """The project has several top-level packages, and none is clearly *the* package."""


_DJANGO_TEMPLATE = "django-best-practices"
_LISTED_CANDIDATES = 6


def detect_package(
    project_root: Path, template: Template | None = None, *, display_path: str = "PATH"
) -> str | None:
    """The package a template should be written for, or ``None`` if there is none.

    Raises ``AmbiguousPackageError`` instead of guessing when the project has
    several top-level packages: the largest one is not necessarily the
    project. In a Django project whose apps sit directly in the project
    folder (NetBox's ``dcim``, ``ipam``, ``circuits`` ...), taking the largest
    app scoped every rule to that one app and treated its subpackages
    (``dcim.api``, ``dcim.tests``) as apps.
    """
    configured = load_check_config(project_root).packages or []
    configured_tops = {name.replace("/", ".").split(".", 1)[0] for name in configured}
    if len(configured_tops) == 1:
        return next(iter(configured_tops))
    structure = detect_project_structure(project_root)
    candidates = package_candidates(structure)
    container = project_root / "src" if structure.get("layout") == "src" else project_root
    code_packages = [
        candidate for candidate in candidates if not is_settings_package(container / candidate)
    ]
    if len(code_packages) == 1:
        return code_packages[0]
    if len(candidates) > 1:
        raise AmbiguousPackageError(
            _ambiguous_package_message(
                project_root, structure, code_packages or candidates, template, display_path
            )
        )
    package = structure.get("top_level_package")
    return package if isinstance(package, str) else None


def _ambiguous_package_message(
    project_root: Path,
    structure: dict[str, object],
    candidates: list[str],
    template: Template | None,
    display_path: str,
) -> str:
    container = project_root / "src" if structure.get("layout") == "src" else project_root
    shown = ", ".join(candidates[:_LISTED_CANDIDATES])
    if len(candidates) > _LISTED_CANDIDATES:
        shown += f" and {len(candidates) - _LISTED_CANDIDATES} more"
    name = template.name if template is not None else "TEMPLATE"
    lines = [
        f"found {len(candidates)} top-level packages ({shown}), so archetype "
        "won't guess which one the rules are for.",
    ]
    django_apps = [
        candidate for candidate in candidates if looks_like_django_app(container / candidate)
    ]
    if template is not None and template.name == _DJANGO_TEMPLATE and len(django_apps) > 1:
        apps = ", ".join(django_apps[:_LISTED_CANDIDATES])
        lines += [
            f"{len(django_apps)} of them look like Django apps ({apps}) sitting directly "
            "in the project folder.",
            "The django-best-practices template expects the apps inside one package "
            "(mysite/billing, mysite/orders): --package with one of these would apply "
            "it to a single app and treat that app's subpackages as apps.",
            "To keep top-level apps apart, list them in an independent([...]) rule "
            "instead: https://archetype-py.com/rules/#independent-packages",
        ]
    else:
        lines.append(f"Pass the package that holds your code: archetype add {name} {display_path} --package NAME")
    return "\n".join(lines)


def django_app_as_package_warning(project_root: Path, package: str, template: Template) -> str | None:
    """Warn when the Django template is pointed at a package that is itself one app."""
    if template.name != _DJANGO_TEMPLATE:
        return None
    structure = detect_project_structure(project_root)
    container = project_root / "src" if structure.get("layout") == "src" else project_root
    package_dir = container.joinpath(*package.split("."))
    if not looks_like_django_app(package_dir):
        return None
    return (
        f"{package} looks like a single Django app (it has apps.py, or models and "
        "migrations). The template treats the packages inside it as apps, so "
        f"{package}.api or {package}.tests would count as separate apps. Pass the "
        "package that contains your apps instead."
    )


def load_graph(project_root: Path) -> tuple[nx.DiGraph[str], Path]:
    """Build the import graph the way ``archetype check`` sees it, and its analysis root."""
    root = project_root.resolve()
    analysis_root = root / "src" if detect_project_structure(root).get("layout") == "src" else root
    config = load_check_config(root)
    graph = build_import_graph(
        analysis_root,
        exclude_patterns=normalize_exclude_patterns(config.exclude_patterns),
        project_root_override=root,
    )
    require_scope_coverage(graph, root)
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
    commented out, and so are the rules that leaves with nothing to check
    (see the module docstring). Without one, every rule is kept.
    """
    validate_package_name(package)

    def for_package(text: str) -> str:
        return re.sub(rf"\b{PLACEHOLDER_PACKAGE}\b", package, text)

    content = for_package(template.source)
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

    pruned = _OPTIONAL_PATTERN_LINE.sub(comment_out, content)
    missing_modules = {
        rule_name
        for rule_name, patterns in template.needs
        if not any(exists(for_package(pattern)) for pattern in patterns)
    }
    rendered.content, rendered.commented_out_rules = _comment_out_idle_rules(
        pruned, missing_modules
    )
    return rendered


def _comment_out_idle_rules(content: str, missing_modules: set[str]) -> tuple[str, list[str]]:
    """Comment out the rules that check nothing, and return their names too.

    ``missing_modules`` names the rules whose modules don't exist, for rules
    where the code alone doesn't show it (see ``Template.needs``).

    A ``with group(...)`` block left without rules is commented out with
    them, since a block that holds only comments is a syntax error.
    """
    lines = content.split("\n")
    idle_names: list[str] = []

    def comment_out(first: int, last: int, indent: int) -> None:
        for index in range(first - 1, last):
            if lines[index]:
                lines[index] = f"{lines[index][:indent]}# {lines[index][indent:]}"

    for block in ast.parse(content).body:
        if not isinstance(block, ast.With):
            continue
        idle = [
            node
            for node in block.body
            if isinstance(node, ast.FunctionDef)
            and (
                not _checks_something(node.body)
                or not missing_modules.isdisjoint(map(_rule_name, node.decorator_list))
            )
        ]
        idle_names += [name for node in idle for name in map(_rule_name, node.decorator_list) if name]
        if len(idle) == len(block.body):
            comment_out(block.lineno, block.end_lineno or block.lineno, block.col_offset)
            continue
        for node in idle:
            comment_out(node.decorator_list[0].lineno, node.end_lineno or node.lineno, node.col_offset)
    return "\n".join(lines), idle_names


def _checks_something(body: list[ast.stmt]) -> bool:
    """Whether a rule body still does any work once its missing patterns are commented out.

    Commenting out patterns can leave a loop over an empty tuple, or
    ``layers([...])`` with fewer than two layers to order. Anything else
    counts as work, so a rule is only dropped when it certainly has none.
    """
    for statement in body:
        if isinstance(statement, ast.For):
            if not _is_empty_literal(statement.iter) and _checks_something(statement.body):
                return True
        elif isinstance(statement, ast.Assign) and any(
            isinstance(node, ast.comprehension) and _is_empty_literal(node.iter)
            for node in ast.walk(statement.value)
        ):
            # The rule collects its modules first, and will never find any.
            return False
        elif isinstance(statement, ast.Expr):
            is_docstring = isinstance(statement.value, ast.Constant)
            if not is_docstring and not _orders_fewer_than_two_layers(statement.value):
                return True
        else:
            return True
    return False


def _is_empty_literal(node: ast.expr) -> bool:
    return isinstance(node, (ast.Tuple, ast.List)) and not node.elts


def _orders_fewer_than_two_layers(expression: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "layers"
        and isinstance(node.args[0], ast.List)
        and len(node.args[0].elts) < 2
        for node in ast.walk(expression)
    )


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

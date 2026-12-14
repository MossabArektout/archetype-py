"""Static safety checks for AI-drafted architecture rules.

Model output is untrusted. Before a draft is compiled or executed, this module
inspects it with ``ast`` and accepts only a narrow subset of Python: one rule
function built from the public Archetype DSL with literal arguments.
"""

from __future__ import annotations

import ast

ALLOWED_IMPORT_NAMES = frozenset(
    {
        "rule",
        "group",
        "imports",
        "module",
        "layers",
        "no_cycles",
        "independent",
        "public_api",
        "deprecated",
        "classes_in",
        "functions_in",
    }
)

_ALLOWED_MODULES = frozenset({"archetype", "archetype.rules"})
_ALLOWED_STARTERS = frozenset(
    {
        "imports",
        "module",
        "layers",
        "no_cycles",
        "independent",
        "public_api",
        "deprecated",
        "classes_in",
        "functions_in",
    }
)
_ALLOWED_METHODS = frozenset(
    {
        "must_not_import",
        "must_not_depend_on",
        "must_only_import_from",
        "max_depth",
        "fan_in_at_most",
        "fan_out_at_most",
        "are_ordered",
        "are_adjacent",
        "only_imported_within",
        "enforce",
        "all_match",
        "must_include",
    }
)


def _is_string(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _is_docstring(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and _is_string(node.value)


def _check_literal(node: ast.expr) -> None:
    if isinstance(node, ast.Constant):
        return
    if isinstance(node, (ast.List, ast.Tuple)):
        for element in node.elts:
            _check_literal(element)
        return
    raise ValueError(
        f"arguments must be literals or lists/tuples of literals, "
        f"found {type(node).__name__}"
    )


def _check_arguments(call: ast.Call) -> None:
    for argument in call.args:
        _check_literal(argument)
    for keyword in call.keywords:
        if keyword.arg is None:
            raise ValueError("keyword splats are not allowed")
        _check_literal(keyword.value)


def _check_chain(call: ast.Call) -> None:
    node: ast.expr = call
    while isinstance(node, ast.Call):
        _check_arguments(node)
        function = node.func
        if isinstance(function, ast.Attribute):
            if function.attr not in _ALLOWED_METHODS:
                raise ValueError(f"method {function.attr!r} is not allowed")
            node = function.value
            continue
        if isinstance(function, ast.Name):
            if function.id not in _ALLOWED_STARTERS:
                raise ValueError(
                    f"call {function.id!r} is not an allowed DSL entry point"
                )
            return
        raise ValueError("a call chain must start at an allowed DSL function")
    raise ValueError("each statement must be a single DSL call chain")


def _check_function(function: ast.FunctionDef) -> None:
    arguments = function.args
    if (
        arguments.posonlyargs
        or arguments.args
        or arguments.vararg
        or arguments.kwonlyargs
        or arguments.kw_defaults
        or arguments.kwarg
        or arguments.defaults
    ):
        raise ValueError(f"rule {function.name!r} must not take arguments")

    if len(function.decorator_list) != 1:
        raise ValueError(
            f"rule {function.name!r} must have exactly one @rule(\"...\") decorator"
        )
    decorator = function.decorator_list[0]
    if not (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Name)
        and decorator.func.id == "rule"
        and not decorator.keywords
        and len(decorator.args) == 1
        and _is_string(decorator.args[0])
    ):
        raise ValueError(
            f"rule {function.name!r} must have exactly one @rule(\"...\") decorator"
        )

    returns = function.returns
    if returns is not None and not (
        isinstance(returns, ast.Constant) and returns.value is None
    ):
        raise ValueError(
            f"rule {function.name!r} must not declare a return type other than None"
        )

    for index, statement in enumerate(function.body):
        if index == 0 and _is_docstring(statement):
            continue
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            _check_chain(statement.value)
            continue
        raise ValueError(
            f"rule {function.name!r} may contain only a docstring and DSL calls"
        )


def _check_import(node: ast.ImportFrom) -> None:
    if node.level != 0 or node.module is None:
        raise ValueError("relative imports are not allowed")
    if any(alias.asname is not None for alias in node.names):
        raise ValueError("import aliases are not allowed")

    names = [alias.name for alias in node.names]
    if node.module == "__future__":
        if names != ["annotations"]:
            raise ValueError("only 'from __future__ import annotations' is allowed")
        return

    if node.module not in _ALLOWED_MODULES:
        raise ValueError(f"importing from {node.module!r} is not allowed")
    for name in names:
        if name not in ALLOWED_IMPORT_NAMES:
            raise ValueError(f"importing {name!r} is not allowed")


def _check_group_block(node: ast.With) -> int:
    if len(node.items) != 1:
        raise ValueError("only a single 'with group(\"...\")' block is allowed")
    item = node.items[0]
    if item.optional_vars is not None:
        raise ValueError("'with group(...)' may not bind a name")
    expression = item.context_expr
    if not (
        isinstance(expression, ast.Call)
        and isinstance(expression.func, ast.Name)
        and expression.func.id == "group"
        and not expression.keywords
        and len(expression.args) == 1
        and _is_string(expression.args[0])
    ):
        raise ValueError("only 'with group(\"...\")' blocks are allowed")

    count = 0
    for statement in node.body:
        if not isinstance(statement, ast.FunctionDef):
            raise ValueError("'with group(...)' may contain only rule functions")
        _check_function(statement)
        count += 1
    return count


def validate_rule_source(source: str) -> ast.Module:
    """Return the parsed module if ``source`` is a safe single rule, else raise."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError(f"not valid Python: {exc}") from exc

    rule_count = 0
    for index, statement in enumerate(tree.body):
        if index == 0 and _is_docstring(statement):
            continue
        if isinstance(statement, ast.ImportFrom):
            _check_import(statement)
            continue
        if isinstance(statement, ast.FunctionDef):
            _check_function(statement)
            rule_count += 1
            continue
        if isinstance(statement, ast.With):
            rule_count += _check_group_block(statement)
            continue
        raise ValueError(
            f"unsupported module-level statement: {type(statement).__name__}"
        )

    if rule_count != 1:
        raise ValueError(f"a draft must contain exactly one rule, found {rule_count}")
    return tree

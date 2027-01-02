"""Configuration loading for CLI behavior."""

from __future__ import annotations

import difflib
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from archetype.analysis.source_tree import is_template_dir


@dataclass(frozen=True)
class CheckConfig:
    """Resolved defaults for `archetype check`."""

    output_format: str | None = None
    quiet: bool | None = None
    group_filter: str | None = None
    exclude_patterns: list[str] | None = None
    workers: int | None = None
    cache: bool | None = None
    rule_policies: dict[str, str] | None = None
    include_type_checking_imports: bool | None = None
    packages: list[str] | None = None
    strict: bool | None = None
    # Where the settings were read from ("archetype.toml" or
    # "[tool.archetype]"), for messages; None when there is no config.
    source: str | None = None


_CHECK_KEYS = frozenset(
    {
        "cache",
        "exclude",
        "excludes",
        "format",
        "group",
        "include_type_checking_imports",
        "packages",
        "quiet",
        "strict",
        "workers",
    }
)
_TOP_LEVEL_KEYS = _CHECK_KEYS | {"check", "defaults", "rules"}
_DEFAULTS_KEYS = _CHECK_KEYS | {"check"}


def _merge_layer(check_cfg: dict[str, object], layer: dict[object, object]) -> None:
    """Apply one config table over the merged settings below it."""
    # `exclude` and `excludes` are the same setting: a layer that sets one
    # replaces either spelling from the layers below.
    if "exclude" in layer:
        check_cfg.pop("excludes", None)
    elif "excludes" in layer:
        check_cfg.pop("exclude", None)
    check_cfg.update(layer)


def _subtable_label(scope: str, name: str) -> str:
    if scope.startswith("[") and scope.endswith("]"):
        return f"{scope[:-1]}.{name}]"
    return f"{scope} [{name}]"


def _warn_unknown_keys(
    mapping: dict[object, object],
    *,
    known: frozenset[str],
    label: str,
) -> None:
    for key in mapping:
        if key in known:
            continue
        key_text = str(key)
        message = f"Warning: unknown key '{key_text}' in {label}."
        matches = difflib.get_close_matches(key_text, sorted(known))
        if matches:
            message += f" Did you mean '{matches[0]}'?"
        print(message, file=sys.stderr)


def _read_toml(path: Path) -> dict[str, object]:
    try:
        payload = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid {path.name}: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"Unable to read {path.name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid {path.name}: expected a TOML table/object.")
    return payload


def _ensure_bool(raw: object, *, field: str, source: str) -> bool:
    if not isinstance(raw, bool):
        raise ValueError(f"Invalid {source} '{field}': expected a boolean.")
    return raw


def _ensure_str(raw: object, *, field: str, source: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"Invalid {source} '{field}': expected a non-empty string.")
    return raw


def _ensure_str_list(raw: object, *, field: str, source: str) -> list[str]:
    if isinstance(raw, str):
        return [raw]
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(
            f"Invalid {source} '{field}': expected a string or array of strings."
        )
    return list(raw)


def _normalize_packages(raw: object, *, field: str, source: str) -> list[str]:
    packages: list[str] = []
    for name in _ensure_str_list(raw, field=field, source=source):
        candidate = name.strip().replace("\\", "/").strip("/")
        for prefix in ("src/", "lib/"):
            if candidate.startswith(prefix):
                candidate = candidate[len(prefix) :]
                break
        candidate = candidate.rstrip("/").rstrip("*").replace("/", ".").strip(".")
        if candidate and candidate not in packages:
            packages.append(candidate)
    return packages


def _ensure_workers(raw: object, *, source: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"Invalid {source} 'workers': expected an integer >= 1.")
    return raw


def _ensure_policy(raw: object, *, field: str, source: str) -> str:
    policy = _ensure_str(raw, field=field, source=source)
    if policy not in {"error", "warning", "off"}:
        raise ValueError(
            f"Invalid {source} '{field}': expected 'error', 'warning', or 'off'."
        )
    return policy


def _parse_rule_policies(raw: object, *, source: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid {source} 'rules': expected a TOML table.")

    policies: dict[str, str] = {}
    for rule_name, raw_rule_cfg in raw.items():
        if not isinstance(rule_name, str) or not rule_name.strip():
            raise ValueError(f"Invalid {source} 'rules': expected non-empty rule names.")

        if isinstance(raw_rule_cfg, str):
            policies[rule_name] = _ensure_policy(
                raw_rule_cfg,
                field=f"rules.{rule_name}",
                source=source,
            )
            continue

        if isinstance(raw_rule_cfg, dict):
            if "policy" not in raw_rule_cfg:
                raise ValueError(
                    f"Invalid {source} 'rules.{rule_name}': missing 'policy'."
                )
            policies[rule_name] = _ensure_policy(
                raw_rule_cfg["policy"],
                field=f"rules.{rule_name}.policy",
                source=source,
            )
            continue

        raise ValueError(
            f"Invalid {source} 'rules.{rule_name}': expected a policy string or table."
        )
    return policies


def _parse_check_config(
    payload: dict[str, object],
    *,
    scope: str,
) -> CheckConfig:
    _warn_unknown_keys(payload, known=_TOP_LEVEL_KEYS, label=scope)

    raw_defaults = payload.get("defaults")
    raw_check = payload.get("check")
    defaults_label = _subtable_label(scope, "defaults")
    raw_defaults_check: object = None
    if isinstance(raw_defaults, dict):
        _warn_unknown_keys(raw_defaults, known=_DEFAULTS_KEYS, label=defaults_label)
        raw_defaults_check = raw_defaults.get("check")
        if raw_defaults_check is not None and not isinstance(raw_defaults_check, dict):
            raise ValueError(
                f"Invalid {scope} 'defaults.check': expected a TOML table."
            )
        if isinstance(raw_defaults_check, dict):
            _warn_unknown_keys(
                raw_defaults_check,
                known=_CHECK_KEYS,
                label=_subtable_label(defaults_label, "check"),
            )
    if raw_check is not None:
        if not isinstance(raw_check, dict):
            raise ValueError(f"Invalid {scope} 'check': expected a TOML table.")
        _warn_unknown_keys(
            raw_check, known=_CHECK_KEYS, label=_subtable_label(scope, "check")
        )

    # Merge, lowest precedence first: top-level keys, then [defaults], then
    # [defaults.check], then [check]. Each layer only overrides the keys it
    # sets, so a top-level `format` still applies when `[check]` only sets
    # `strict`.
    check_cfg = dict(payload)
    for layer in (raw_defaults, raw_defaults_check, raw_check):
        if isinstance(layer, dict):
            _merge_layer(check_cfg, layer)

    output_format: str | None = None
    quiet: bool | None = None
    group_filter: str | None = None
    exclude_patterns: list[str] | None = None
    workers: int | None = None
    cache: bool | None = None
    include_type_checking_imports: bool | None = None
    packages: list[str] | None = None
    strict: bool | None = None
    rule_policies = _parse_rule_policies(payload.get("rules"), source=scope)

    if "format" in check_cfg:
        format_value = _ensure_str(check_cfg["format"], field="format", source=scope)
        if format_value not in {"text", "json", "sarif"}:
            raise ValueError(
                f"Invalid {scope} 'format': expected 'text', 'json', or 'sarif'."
            )
        output_format = format_value

    if "quiet" in check_cfg:
        quiet = _ensure_bool(check_cfg["quiet"], field="quiet", source=scope)

    if "group" in check_cfg:
        group_filter = _ensure_str(check_cfg["group"], field="group", source=scope)

    if "exclude" in check_cfg:
        exclude_patterns = _ensure_str_list(
            check_cfg["exclude"], field="exclude", source=scope
        )
    elif "excludes" in check_cfg:
        exclude_patterns = _ensure_str_list(
            check_cfg["excludes"], field="excludes", source=scope
        )

    if "workers" in check_cfg:
        workers = _ensure_workers(check_cfg["workers"], source=scope)

    if "cache" in check_cfg:
        cache = _ensure_bool(check_cfg["cache"], field="cache", source=scope)

    if "include_type_checking_imports" in check_cfg:
        include_type_checking_imports = _ensure_bool(
            check_cfg["include_type_checking_imports"],
            field="include_type_checking_imports",
            source=scope,
        )

    if "packages" in check_cfg:
        packages = _normalize_packages(check_cfg["packages"], field="packages", source=scope)
    if "strict" in check_cfg:
        strict = _ensure_bool(check_cfg["strict"], field="strict", source=scope)

    return CheckConfig(
        output_format=output_format,
        quiet=quiet,
        group_filter=group_filter,
        exclude_patterns=exclude_patterns,
        workers=workers,
        cache=cache,
        rule_policies=rule_policies,
        include_type_checking_imports=include_type_checking_imports,
        packages=packages,
        strict=strict,
        source=scope,
    )


def unknown_rule_policies(config: CheckConfig, rule_names: Iterable[str]) -> list[str]:
    """Describe each ``[rules]`` entry that names no rule the rules file defines.

    Call it once ``architecture.py`` has registered its rules. A policy is
    matched to a rule by exact name, so a misspelled one is never applied:
    the rule keeps its own severity, and a rule meant to be a warning or off
    fails the run with nothing saying why.
    """
    if not config.rule_policies:
        return []
    known = sorted(set(rule_names))
    label = _subtable_label(config.source or "configuration", "rules")
    messages = []
    for name in config.rule_policies:
        if name in known:
            continue
        message = f"unknown rule '{name}' in {label}; its policy is not applied."
        matches = difflib.get_close_matches(name, known)
        if matches:
            message += f" Did you mean '{matches[0]}'?"
        messages.append(message)
    return messages


def warn_unknown_rule_policies(config: CheckConfig, rule_names: Iterable[str]) -> None:
    """Print a warning for each ``[rules]`` entry that names no rule (see above)."""
    for message in unknown_rule_policies(config, rule_names):
        print(f"Warning: {message}", file=sys.stderr)


def load_check_config(project_root: Path) -> CheckConfig:
    """Load check defaults from archetype.toml, falling back to pyproject.toml."""
    root = project_root.resolve()

    archetype_config_path = root / "archetype.toml"
    if archetype_config_path.is_file():
        payload = _read_toml(archetype_config_path)
        return _parse_check_config(payload, scope="archetype.toml")

    pyproject_path = root / "pyproject.toml"
    if not pyproject_path.is_file():
        return CheckConfig(exclude_patterns=[])

    pyproject_payload = _read_toml(pyproject_path)
    tool = pyproject_payload.get("tool")
    if not isinstance(tool, dict):
        return CheckConfig(exclude_patterns=[])
    archetype = tool.get("archetype")
    if not isinstance(archetype, dict):
        return CheckConfig(exclude_patterns=[])
    return _parse_check_config(archetype, scope="[tool.archetype]")


def load_exclude_patterns(project_root: Path) -> list[str]:
    """Backward-compatible helper for exclusion-only lookups."""
    return list(load_check_config(project_root).exclude_patterns or [])


_SCOPE_EXCLUDED_DIRS = {
    "tests",
    "test",
    "docs",
    "doc",
    "scripts",
    "build",
    "examples",
    "example",
    "benchmarks",
}

# Tooling modules left out of the fallback scope wherever they sit at a
# scope root. ``architecture`` is deliberately not here: only the
# project-root ``architecture.py`` (the rules file) is tooling, so a real
# module such as ``myapp/architecture.py`` or ``src/architecture.py``
# stays in scope. The root case is handled where the project root is known
# (``_scope_names`` / ``top_level_modules_out_of_scope`` below, and the
# project-root path check in ``build_import_graph``).
_TOOLING_MODULE_NAMES = {
    "conftest",
    "noxfile",
    "setup",
}

_SCOPE_IGNORED_DIRS = {
    "__pycache__",
    "venv",
    "env",
    "node_modules",
    "site-packages",
}


def _last_path_part(names: list[str]) -> list[str]:
    """Return the import name of each package path (``lib/myapp`` -> ``myapp``)."""
    parts: list[str] = []
    for name in names:
        normalized = name.strip().replace("\\", "/").rstrip("/")
        if normalized:
            parts.append(normalized.rsplit("/", 1)[-1])
    return parts


def _package_names_in_build_value(raw: object) -> list[str]:
    if isinstance(raw, str):
        return [raw]
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for item in raw:
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, dict) and isinstance(item.get("include"), str):
            names.append(item["include"])
    return names


def _poetry_package_path(include: str) -> str | None:
    """Return the package path of a Poetry ``include``, which may be a file pattern.

    ``app/**/*.py`` -> ``app``. Returns ``None`` when the pattern names no
    package, such as ``**/*.py`` or ``src/**/*.py``.
    """
    parts = [
        part
        for part in include.strip().replace("\\", "/").split("/")
        if part not in {"", "."}
    ]
    wildcard = next(
        (i for i, part in enumerate(parts) if any(char in part for char in "*?[")),
        None,
    )
    if wildcard is None:
        return include
    before = parts[:wildcard]
    if before and before not in (["src"], ["lib"]):
        return "/".join(before)
    # ``app*`` names a package by prefix; ``_normalize_packages`` handles it.
    prefix = parts[wildcard].rstrip("*")
    if (
        wildcard == len(parts) - 1
        and prefix
        and not any(char in prefix for char in "*?[")
    ):
        return "/".join(parts)
    return None


def _detect_packages_from_pyproject(project_root: Path) -> tuple[list[str], bool]:
    """Return declared package names and whether detection was uncertain."""
    pyproject_path = project_root.resolve() / "pyproject.toml"
    if not pyproject_path.is_file():
        return [], False
    try:
        payload = _read_toml(pyproject_path)
    except ValueError:
        return [], False

    tool = payload.get("tool")
    if not isinstance(tool, dict):
        return [], False

    found: list[str] = []
    uncertain = False
    hatch = tool.get("hatch")
    if isinstance(hatch, dict):
        build = hatch.get("build")
        if isinstance(build, dict):
            if "packages" in build:
                found.extend(
                    _last_path_part(_package_names_in_build_value(build["packages"]))
                )
            targets = build.get("targets")
            if isinstance(targets, dict):
                for target in targets.values():
                    if isinstance(target, dict) and "packages" in target:
                        found.extend(
                            _last_path_part(
                                _package_names_in_build_value(target["packages"])
                            )
                        )

    setuptools = tool.get("setuptools")
    if isinstance(setuptools, dict):
        declared = setuptools.get("packages")
        if isinstance(declared, dict):
            find = declared.get("find")
            if isinstance(find, dict):
                if "include" in find:
                    found.extend(_package_names_in_build_value(find["include"]))
                elif "where" in find:
                    # Without ``include`` every package under ``where`` may be
                    # part of the project; leave the scope unrestricted.
                    uncertain = True
        elif declared is not None:
            found.extend(_package_names_in_build_value(declared))

    poetry = tool.get("poetry")
    if isinstance(poetry, dict) and "packages" in poetry:
        for include in _package_names_in_build_value(poetry["packages"]):
            package_path = _poetry_package_path(include)
            if package_path is None:
                # The pattern can match any package; leave the scope unrestricted.
                uncertain = True
            else:
                found.append(package_path)

    uv = tool.get("uv")
    if isinstance(uv, dict):
        build_backend = uv.get("build-backend")
        if isinstance(build_backend, dict) and "module-name" in build_backend:
            found.extend(_package_names_in_build_value(build_backend["module-name"]))

    return (
        _normalize_packages(found, field="packages", source="pyproject.toml"),
        uncertain,
    )


def detect_packages_from_pyproject(project_root: Path) -> list[str]:
    """Read package names declared by hatch, setuptools, poetry or uv."""
    found, uncertain = _detect_packages_from_pyproject(project_root)
    return [] if uncertain else found


def _is_container_dir(path: Path) -> bool:
    """Return whether ``path`` is a package-container dir like ``src/``/``lib/``.

    A container holds packages but is not itself a package (no
    ``__init__.py``), so its children are the top-level import names.
    """
    return path.is_dir() and not (path / "__init__.py").is_file()


def _scope_roots(project_root: Path) -> list[Path]:
    root = project_root.resolve()
    roots = [root]
    src = root / "src"
    if src.is_dir():
        roots.append(src)
    lib = root / "lib"
    if _is_container_dir(lib):
        roots.append(lib)
    return roots


def _scope_names(root: Path, *, project_root: Path) -> list[str]:
    """Return the top-level package and module names under one scope root."""
    # Only the project-root ``architecture.py`` is the rules file; an
    # ``architecture.py`` under ``src/``/``lib/`` (or inside a package) is a
    # real top-level module and belongs in the fallback scope.
    at_project_root = root == project_root.resolve()
    names: list[str] = []
    try:
        children = sorted(root.iterdir())
    except OSError:
        return names
    for child in children:
        if (
            child.name.startswith(".")
            or child.name in _SCOPE_EXCLUDED_DIRS
            or child.name in _SCOPE_IGNORED_DIRS
        ):
            continue
        if child.is_dir():
            if is_template_dir(child.name):
                continue
            if root == project_root and (
                child.name == "src" or (child.name == "lib" and _is_container_dir(child))
            ):
                continue
            names.append(child.name)
        elif (
            child.suffix == ".py"
            and child.stem not in _TOOLING_MODULE_NAMES
            and not (at_project_root and child.stem == "architecture")
        ):
            names.append(child.stem)
    return names


def resolve_packages(project_root: Path, configured: list[str] | None = None) -> list[str]:
    """Resolve the packages that define the import-graph analysis scope.

    An explicit ``packages`` setting wins. Otherwise the packages declared by
    the build backend in ``pyproject.toml`` are used, followed by top-level
    packages, namespace directories and modules. An empty result leaves the
    scope unrestricted, so projects without a package still work.

    ``configured=None`` (the default) loads the setting from the project
    config; pass ``[]`` when the caller has already loaded that config (or
    deliberately disabled it) so the scope is resolved only once per command
    and the config file is not re-read.
    """
    if configured is None:
        try:
            configured = load_check_config(project_root).packages
        except ValueError:
            configured = None
    if configured:
        return _normalize_packages(configured, field="packages", source="configuration")
    detected, uncertain = _detect_packages_from_pyproject(project_root)
    if uncertain:
        return []
    if detected:
        return detected
    packages: list[str] = []
    for root in _scope_roots(project_root):
        for name in _scope_names(root, project_root=project_root):
            if name not in packages:
                packages.append(name)
    return packages


def top_level_modules_out_of_scope(project_root: Path, packages: list[str]) -> list[str]:
    """Return top-level ``.py`` files (project-relative) left out of ``packages``.

    Tooling modules (``setup.py``, ``conftest.py``, ``noxfile.py`` and the
    root ``architecture.py``) are never reported: they are left out on
    purpose. An unrestricted scope (empty ``packages``) leaves nothing out.
    """
    if not packages:
        return []
    root = project_root.resolve()
    scope_names = {package.split(".", 1)[0] for package in packages if package}
    candidates: list[Path] = [root]
    src = root / "src"
    if src.is_dir():
        candidates.append(src)
    lib = root / "lib"
    if _is_container_dir(lib):
        candidates.append(lib)
    left_out: list[str] = []
    for candidate in candidates:
        # Only the project-root ``architecture.py`` is tooling; one under
        # ``src/``/``lib/`` is a real module, so it is reported when the
        # scope leaves it out instead of being silently exempted.
        at_project_root = candidate == root
        try:
            children = sorted(candidate.glob("*.py"))
        except OSError:
            continue
        for child in children:
            if (
                child.stem in _TOOLING_MODULE_NAMES
                or (at_project_root and child.stem == "architecture")
                or child.stem in scope_names
            ):
                continue
            left_out.append(child.relative_to(root).as_posix())
    return left_out

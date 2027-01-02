"""Project structure detection and architecture.py scaffolding helpers."""

from __future__ import annotations

from pathlib import Path

_EXCLUDED_TOP_LEVEL_DIRS = {"tests", "test", "docs", "doc", "scripts", "build"}
_LAYER_GROUPS = [
    ("top", ["api", "views", "routes", "handlers", "endpoints"]),
    ("middle", ["services", "use_cases", "business"]),
    ("bottom", ["db", "database", "models", "repositories", "dal"]),
]


def _is_test_file(path: Path) -> bool:
    name = path.name
    lowered = name.lower()
    return lowered.startswith("test_") or lowered.endswith("_test.py")


def _iter_python_files(package_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in package_root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        if any(part.lower() in {"tests", "test"} for part in path.parts):
            continue
        if _is_test_file(path):
            continue
        files.append(path)
    return files


def detect_project_structure(
    project_root: Path,
    *,
    include_namespace: bool = False,
    exclude_patterns: list[str] | None = None,
    packages: list[str] | None = None,
) -> dict[str, object]:
    """Detect package and architecture hints from a project root."""
    root = project_root.resolve()

    src_root = root / "src"
    src_candidates: list[tuple[Path, int]] = []
    if src_root.is_dir():
        for child in src_root.iterdir():
            if not child.is_dir():
                continue
            if not (child / "__init__.py").is_file():
                continue
            python_file_count = len(_iter_python_files(child))
            src_candidates.append((child, python_file_count))

    if src_candidates:
        src_candidates.sort(key=lambda item: (-item[1], item[0].name))
        package_root, total_python_files = src_candidates[0]
        package_name = package_root.name

        detected_layers: list[str] = []
        for _, layer_names in _LAYER_GROUPS:
            for layer_name in layer_names:
                layer_path = package_root / layer_name
                if layer_path.is_dir():
                    detected_layers.append(f"{package_name}.{layer_name}")

        internal_paths: list[str] = []
        for directory in package_root.rglob("internal"):
            if not directory.is_dir():
                continue
            if "__pycache__" in directory.parts:
                continue
            relative = directory.relative_to(package_root)
            module_path = ".".join([package_name, *relative.parts])
            internal_paths.append(module_path)

        internal_paths = sorted(set(internal_paths))
        return {
            "top_level_package": package_name,
            "detected_layers": detected_layers,
            "has_internal": bool(internal_paths),
            "internal_paths": internal_paths,
            "total_python_files": total_python_files,
            "layout": "src",
            "package_candidates": [child.name for child, _ in src_candidates],
        }

    candidates: list[tuple[Path, int]] = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        if child.name in _EXCLUDED_TOP_LEVEL_DIRS:
            continue
        if not (child / "__init__.py").is_file():
            continue
        python_file_count = len(_iter_python_files(child))
        candidates.append((child, python_file_count))

    if not candidates and include_namespace:
        # Namespace packages and nested src layouts have no __init__.py at
        # the project root. Reuse the same module discovery as the analyzer.
        from archetype.analysis.imports import (
            MODULE_FILES_KEY,
            ImportGraphBuildError,
            build_import_graph,
        )

        try:
            graph = build_import_graph(root, exclude_patterns=exclude_patterns, packages=packages or ())
        except ImportGraphBuildError:
            # The command's analysis step reports source errors with context.
            graph = None
        files_by_package: dict[str, set[str]] = {}
        for module, data in graph.nodes(data=True) if graph is not None else ():
            for file in data.get(MODULE_FILES_KEY, ()):
                path = Path(file)
                if not path.is_relative_to(root):
                    continue
                relative = path.relative_to(root)
                if (
                    len(relative.parts) < 2
                    or module.split(".", 1)[0] not in relative.parts[:-1]
                    or relative.parts[0].lower() in _EXCLUDED_TOP_LEVEL_DIRS
                    or _is_test_file(path)
                    or any(part.lower() in {"tests", "test"} for part in relative.parts)
                ):
                    continue
                files_by_package.setdefault(module.split(".", 1)[0], set()).add(file)
        if files_by_package:
            names = sorted(
                files_by_package, key=lambda name: (-len(files_by_package[name]), name)
            )
            package = names[0]
            modules = [
                name
                for name in graph
                if name == package or name.startswith(package + ".")
            ]
            layers = [
                f"{package}.{layer}"
                for _, group in _LAYER_GROUPS
                for layer in group
                if any(
                    name == f"{package}.{layer}"
                    or name.startswith(f"{package}.{layer}.")
                    for name in modules
                )
            ]
            internal = sorted(
                {
                    ".".join(name.split(".")[: name.split(".").index("internal") + 1])
                    for name in modules
                    if "internal" in name.split(".")[1:]
                }
            )
            return {
                "top_level_package": package,
                "detected_layers": layers,
                "has_internal": bool(internal),
                "internal_paths": internal,
                "total_python_files": len(set().union(*files_by_package.values())),
                "layout": "namespace",
                "package_candidates": names,
            }
        return {
            "top_level_package": None,
            "detected_layers": [],
            "has_internal": False,
            "internal_paths": [],
            "total_python_files": 0,
            "layout": "unknown",
            "package_candidates": [],
        }

    if not candidates:
        return {
            "top_level_package": None, "detected_layers": [], "has_internal": False,
            "internal_paths": [], "total_python_files": 0, "layout": "unknown",
            "package_candidates": [],
        }
    candidates.sort(key=lambda item: (-item[1], item[0].name))
    package_root, total_python_files = candidates[0]
    package_name = package_root.name

    detected_layers: list[str] = []
    for _, layer_names in _LAYER_GROUPS:
        for layer_name in layer_names:
            layer_path = package_root / layer_name
            if layer_path.is_dir():
                detected_layers.append(f"{package_name}.{layer_name}")

    internal_paths: list[str] = []
    for directory in package_root.rglob("internal"):
        if not directory.is_dir():
            continue
        if "__pycache__" in directory.parts:
            continue
        relative = directory.relative_to(package_root)
        module_path = ".".join([package_name, *relative.parts])
        internal_paths.append(module_path)

    internal_paths = sorted(set(internal_paths))

    return {
        "top_level_package": package_name,
        "detected_layers": detected_layers,
        "has_internal": bool(internal_paths),
        "internal_paths": internal_paths,
        "total_python_files": total_python_files,
        "layout": "flat",
        "package_candidates": [child.name for child, _ in candidates],
    }


def detect_src_root(project_root: Path) -> Path | None:
    """Return ``src/`` when the project keeps its packages there, else None."""
    if detect_project_structure(project_root).get("layout") == "src":
        return project_root / "src"
    return None


def looks_like_django_app(package_dir: Path) -> bool:
    """Whether a package directory is a Django app (``apps.py``, or models and migrations)."""
    if (package_dir / "apps.py").is_file():
        return True
    has_models = (package_dir / "models.py").is_file() or (package_dir / "models").is_dir()
    return has_models and (package_dir / "migrations").is_dir()


def is_settings_package(package_dir: Path) -> bool:
    """Whether a package is a Django project's configuration (settings plus urls/wsgi/asgi).

    Such a package (``config/`` in cookiecutter-django, ``mysite/`` in
    ``startproject``) wires the project together; it is not the code rules
    are written for.
    """
    has_settings = (package_dir / "settings.py").is_file() or (package_dir / "settings").is_dir()
    return has_settings and any(
        (package_dir / name).is_file() for name in ("urls.py", "wsgi.py", "asgi.py")
    )


def package_candidates(structure: dict[str, object]) -> list[str]:
    """Every top-level package detection found, largest first.

    ``top_level_package`` is the first of them. When there are several, it
    is only the largest, not necessarily the one that holds the project: a
    Django project whose apps sit directly in the project folder (NetBox's
    ``dcim``, ``ipam``, ``circuits`` ...) has no single package, and picking
    the largest app would scope every rule to that one app.
    """
    candidates = structure.get("package_candidates")
    return [name for name in candidates if isinstance(name, str)] if isinstance(candidates, list) else []


def generate_architecture_py(structure: dict[str, object]) -> str:
    """Generate architecture.py content from detected structure metadata."""
    top_level_package = structure.get("top_level_package")
    detected_layers = list(structure.get("detected_layers", []))
    internal_paths = list(structure.get("internal_paths", []))
    layout = structure.get("layout")

    needs_layers_rule = len(detected_layers) >= 2
    needs_boundaries = bool(internal_paths)
    needs_placeholder = not detected_layers

    base_imports = ["rule"]
    if needs_placeholder:
        base_imports.append("imports")

    rule_imports = ["no_cycles"]
    if needs_layers_rule:
        rule_imports.append("layers")
    if needs_boundaries:
        rule_imports.append("module")

    if layout == "src" and isinstance(top_level_package, str):
        layout_line = f"# Detected layout: src (package found at src/{top_level_package})"
    elif layout == "flat" and isinstance(top_level_package, str):
        layout_line = f"# Detected layout: flat (package found at {top_level_package}/)"
    elif layout == "namespace" and isinstance(top_level_package, str):
        layout_line = f"# Detected layout: namespace (package {top_level_package})"
    else:
        layout_line = "# Detected layout: unknown (package not detected)"

    lines: list[str] = [
        "# Generated by archetype init",
        layout_line,
        "# Customize these rules for your project",
        "",
        f"from archetype import {', '.join(base_imports)}",
        f"from archetype.rules import {', '.join(rule_imports)}",
        "",
    ]

    if needs_layers_rule:
        lines.extend(
            [
                "# Enforces that lower-level layers do not import higher-level layers.",
                "@rule('enforce-layer-order')",
                "def _enforce_layer_order() -> None:",
                f"    layers({detected_layers!r}).are_ordered()",
                "",
            ]
        )

    for internal_path in internal_paths:
        parent = internal_path.rsplit(".internal", 1)[0]
        lines.extend(
            [
                f"# Enforces that {internal_path} is imported only from within {parent}.",
                f"@rule('protect-{internal_path.replace('.', '-')}')",
                f"def _protect_{internal_path.replace('.', '_')}() -> None:",
                f"    module('{internal_path}').only_imported_within('{parent}')",
                "",
            ]
        )

    if needs_placeholder:
        source_package = (
            top_level_package if isinstance(top_level_package, str) else "your_package"
        )
        lines.extend(
            [
                "# Demonstrates a forbidden dependency rule you should customize for this project.",
                "@rule('placeholder-forbidden-import')",
                "def _placeholder_forbidden_import() -> None:",
                f"    imports('{source_package}').must_not_import('{source_package}.infrastructure')",
                "",
            ]
        )

    cycle_target = top_level_package if isinstance(top_level_package, str) else None
    lines.extend(
        [
            "# Enforces that import cycles are not allowed in the selected module scope.",
            "@rule('no-import-cycles')",
            "def _no_import_cycles() -> None:",
            (
                f"    no_cycles('{cycle_target}')"
                if cycle_target is not None
                else "    no_cycles()"
            ),
            "",
        ]
    )

    return "\n".join(lines)


def find_existing_architecture_py(project_root: Path) -> Path | None:
    """Return the existing architecture.py path in project root if present."""
    architecture_path = project_root.resolve() / "architecture.py"
    return architecture_path if architecture_path.is_file() else None


def write_architecture_py(project_root: Path, content: str) -> Path:
    """Write architecture.py in project root without overwriting existing files."""
    architecture_path = project_root.resolve() / "architecture.py"
    if architecture_path.exists():
        raise FileExistsError(f"architecture.py already exists at {architecture_path}")
    architecture_path.write_text(content, encoding="utf-8")
    return architecture_path

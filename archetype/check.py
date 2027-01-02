"""Command-line entry points and orchestration for running architecture checks."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import traceback
import uuid
from pathlib import Path
from typing import Any, TypeVar

import click
from click.core import ParameterSource
from click.shell_completion import CompletionItem, get_completion_class

from archetype import graph_export, migrate, templates
from archetype.analysis.cache import (
    CacheClearError,
    clear_cache,
    compute_file_signatures,
    get_cache_dir,
    get_cache_path,
    is_cache_valid,
    load_cached_graph,
)
from archetype.analysis.codeowners import load_codeowners
from archetype.analysis.coverage import (
    ScopeCoverage,
    format_duplicate_modules,
    format_scope_coverage,
    format_unanalyzed_packages,
    require_modules,
    scope_coverage,
)
from archetype.analysis.git_utils import get_files_changed_from, get_repository_root
from archetype.analysis.imports import (
    ImportGraphBuildError,
    build_import_graph,
    discover_package_roots,
    format_rules_syntax_error,
    unanalyzed_packages,
)
from archetype.analysis.models import RuleResult, Violation
from archetype.analysis.path_filters import filter_excluded_paths, is_path_excluded
from archetype.analysis.pattern import find_matching_nodes
from archetype.baseline import (
    ViolationCounts,
    apply_baseline,
    build_baseline_payload,
    load_baseline,
    write_baseline,
)
from archetype.config import (
    load_check_config,
    resolve_packages,
    top_level_modules_out_of_scope,
    warn_unknown_rule_policies,
)
from archetype.dsl.query import load_project
from archetype.infer import Inference, build_inferred_architecture, summarize_names
from archetype.init import (
    detect_project_structure,
    detect_src_root,
    find_existing_architecture_py,
    generate_architecture_py,
    package_candidates,
    write_architecture_py,
)
from archetype.reporter import (
    format_github_annotations,
    format_results_json,
    format_results_sarif,
    print_results,
)
from archetype.rule import registry
from archetype.trend import (
    append_trend_entry,
    build_trend_entry,
    format_trend_text,
    load_trend_entries,
)

T = TypeVar("T")
_HOOK_BEGIN_MARKER = "# >>> archetype pre-commit hook >>>"
_HOOK_END_MARKER = "# <<< archetype pre-commit hook <<<"


def _run_git(project_path: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(project_path), *args],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise ValueError("Git executable not found on PATH.") from exc
    except subprocess.CalledProcessError as exc:
        details = exc.stderr.strip() or exc.stdout.strip() or str(exc)
        raise ValueError(details) from exc
    return completed.stdout.strip()


def _resolve_git_hook_paths(project_path: Path) -> tuple[Path, Path]:
    try:
        repo_root = Path(_run_git(project_path, "rev-parse", "--show-toplevel")).resolve()
        # Git answers relative to the folder it runs in, so ask from the root.
        hook_path_raw = Path(
            _run_git(repo_root, "rev-parse", "--git-path", "hooks/pre-commit")
        )
    except ValueError as exc:
        raise ValueError(f"Unable to resolve git hooks path: {exc}") from exc
    hook_path = (
        hook_path_raw
        if hook_path_raw.is_absolute()
        else (repo_root / hook_path_raw).resolve()
    )
    return repo_root, hook_path


def _hook_check_argument(project_path: Path, repo_root: Path) -> str:
    """Return the project folder as the hook passes it to ``archetype check``."""
    folder = project_path.relative_to(repo_root).as_posix()
    if folder == ".":
        return '"$repo_root"'
    # These characters are special inside double quotes in a shell script.
    escaped = re.sub(r'([$`"\\])', r"\\\1", folder)
    return f'"$repo_root/{escaped}"'


def _managed_pre_commit_block(check_arguments: list[str]) -> str:
    return "\n".join(
        [
            _HOOK_BEGIN_MARKER,
            "if ! command -v archetype >/dev/null 2>&1; then",
            "  echo \"archetype: CLI not found on PATH. Install archetype to run checks.\" >&2",
            "  exit 1",
            "fi",
            "",
            "repo_root=\"$(git rev-parse --show-toplevel 2>/dev/null)\"",
            "if [ -z \"$repo_root\" ]; then",
            "  echo \"archetype: unable to resolve repository root.\" >&2",
            "  exit 1",
            "fi",
            "",
            *(f"archetype check {argument} || exit 1" for argument in check_arguments),
            _HOOK_END_MARKER,
            "",
        ]
    )


def _render_pre_commit_hook(existing: str | None, check_argument: str) -> tuple[str, str]:
    block = _managed_pre_commit_block([check_argument])
    if existing is None or not existing.strip():
        return ("#!/bin/sh\n\n" + block, "created")

    if _HOOK_BEGIN_MARKER in existing and _HOOK_END_MARKER in existing:
        pattern = (
            rf"{re.escape(_HOOK_BEGIN_MARKER)}.*?{re.escape(_HOOK_END_MARKER)}\n?"
        )
        # Keep the projects already in the block, so installing the hook for a
        # second project of a monorepo does not stop checking the first.
        current = re.search(pattern, existing, flags=re.DOTALL)
        arguments = re.findall(
            r'^archetype check (".*")', current.group(0) if current else "", flags=re.MULTILINE
        )
        if check_argument not in arguments:
            arguments.append(check_argument)
        block = _managed_pre_commit_block(arguments)
        updated = re.sub(pattern, lambda _match: block, existing, flags=re.DOTALL)
        if updated == existing:
            return (existing, "unchanged")
        return (updated, "updated")

    updated = existing.rstrip("\n") + "\n\n" + block
    return (updated, "appended")


def _warn_about_skipped_code(
    coverage: ScopeCoverage | None,
    project_path: Path,
    *,
    exclude_patterns: list[str],
    packages: list[str],
) -> bool:
    """Print a warning for each kind of project code the rules don't see or mix up.

    Shared by ``check`` and ``init --infer``, so the rules are never written
    without a warning that checking them would print. Returns whether imports
    or packages were missed, or modules with the same name merged; modules left
    out by ``packages`` don't count.
    """
    missed = False
    if coverage is not None and not coverage.is_complete:
        headline, *details = format_scope_coverage(coverage, project_path)
        label = "Error" if coverage.is_blocking else "Warning"
        click.echo(f"{label}: {headline}", err=True)
        for line in details:
            click.echo(line, err=True)
        if coverage.is_blocking:
            return True
        missed = True

    if coverage is not None and coverage.duplicates:
        headline, *details = format_duplicate_modules(coverage.duplicates, project_path)
        click.echo(f"Warning: {headline}", err=True)
        for line in details:
            click.echo(line, err=True)
        missed = True

    unanalyzed = unanalyzed_packages(
        project_path, exclude_patterns=exclude_patterns, packages=packages
    )
    if unanalyzed:
        click.echo(f"Warning: {format_unanalyzed_packages(unanalyzed)}", err=True)
        missed = True

    # A restricted scope can silently drop top-level modules (e.g. an
    # ``app.py`` next to a packaged ``models/``). Tooling modules such as
    # ``setup.py``/``conftest.py``/the root ``architecture.py`` are excluded
    # by ``top_level_modules_out_of_scope``; warn about the rest so dropped
    # code is visible, as ``doctor`` does.
    left_out = [
        name
        for name in top_level_modules_out_of_scope(project_path, packages)
        if not is_path_excluded(project_path / name, project_path, exclude_patterns)
    ]
    if left_out:
        click.echo(f"Warning: Left out of scope: {', '.join(left_out)}", err=True)
    return missed


def _scope_results_to_changed_files(
    results: list[RuleResult],
    *,
    changed_files: set[Path],
    project_root: Path,
) -> None:
    resolved_root = project_root.resolve()

    def is_changed_file(violation_file: Path) -> bool:
        violation_path = (
            (resolved_root / violation_file).resolve()
            if not violation_file.is_absolute()
            else violation_file.resolve()
        )
        return violation_path in changed_files

    def is_changed(violation: Violation) -> bool:
        # A violation is in scope if its anchor file or any file along the
        # import path/cycle that produced it changed.
        if is_changed_file(Path(violation.file)):
            return True
        return any(is_changed_file(Path(edge_file)) for edge_file in violation.edge_files)

    for result in results:
        if result.skipped or result.error is not None:
            continue
        if not result.violations and not result.suppressed_violations:
            continue

        result.violations = [
            violation for violation in result.violations if is_changed(violation)
        ]
        result.suppressed_violations = [
            violation for violation in result.suppressed_violations if is_changed(violation)
        ]
        if not result.violations:
            result.passed = True
            result.warned = False


def _count_violations(results: list[RuleResult]) -> ViolationCounts:
    total = 0
    suppressed = 0
    for result in results:
        if result.skipped or result.error is not None:
            continue
        total += len(result.violations) + len(result.suppressed_violations)
        suppressed += len(result.suppressed_violations)
    return ViolationCounts(total=total, new=total - suppressed, suppressed=suppressed)


def _is_rules_file_error(exc: SyntaxError, architecture_file: Path) -> bool:
    if not exc.filename:
        return False
    try:
        return architecture_file.samefile(exc.filename)
    except (OSError, ValueError):
        return False


def _changed_from_error(ref: str, exc: Exception) -> list[str]:
    """Explain why --changed-from could not list the changed files, and what to do.

    Returns the error line and, when there is one, a line with the fix.
    """
    if isinstance(exc, FileNotFoundError):
        return [f"--changed-from '{ref}' needs git, and git was not found on PATH."]
    if not isinstance(exc, subprocess.CalledProcessError):
        return [f"unable to run git for --changed-from '{ref}': {exc}"]
    details = exc.stderr or ""
    if isinstance(details, bytes):
        details = details.decode("utf-8", errors="replace")
    details = details.strip()
    if "not a git repository" in details:
        return [
            f"--changed-from '{ref}' failed: {details}",
            "Run archetype inside a git repository, or leave out --changed-from.",
        ]
    command = exc.cmd if isinstance(exc.cmd, list) else []
    if not details and exc.returncode == 1 and "merge-base" in command:
        # merge-base prints nothing when the two have no commit in common,
        # which in CI almost always means a shallow clone.
        details = (
            f"'{ref}' and HEAD have no commit in common in this clone, "
            "which usually means its history is shallow"
        )
    remote, _, branch = ref.partition("/") if "/" in ref else ("origin", "", ref)
    return [
        f"--changed-from '{ref}' failed: {details or exc}",
        f"Make sure '{ref}' and its history are in this clone: fetch it, for example "
        f"git fetch {remote} {branch}, and in CI check out the full history "
        "(fetch-depth: 0 with actions/checkout).",
    ]


def _describe_rules_file_error(exc: Exception, architecture_file: Path) -> str:
    """Return the end of the error for an exception raised while architecture.py ran.

    That is `` (line N): Type: message``, where N is the last line of
    architecture.py the traceback passes through: where the error was raised,
    or the call or import in architecture.py that led to it. Without such a
    line, it is ``: Type: message``.
    """
    rules_file = architecture_file.resolve()
    line = None
    for frame, frame_line in traceback.walk_tb(exc.__traceback__):
        try:
            if Path(frame.f_code.co_filename).resolve() == rules_file:
                line = frame_line
        except (OSError, ValueError):
            continue
    text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return f" (line {line}): {text}" if line is not None else f": {text}"


class _LiteralPatternGroup(click.Group):
    """Leave pattern expansion to Archetype rather than Click on Windows."""

    def main(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("windows_expand_args", False)
        return super().main(*args, **kwargs)


@click.group(cls=_LiteralPatternGroup)
@click.version_option(package_name="archetype-py", prog_name="archetype")
def cli() -> None:
    """Enforce architectural rules as code in Python projects.

    \b
    Examples:
      archetype init --infer             Generate rules from your existing imports
      archetype check                    Run architecture rules
      archetype check --format sarif     Write results in SARIF format for CI tools
    """
    if sys.platform == "win32":
        # Windows can default stdout/stderr to a legacy codepage (e.g. cp1252)
        # when not attached to a real console, such as under pre-commit or a
        # redirected/piped CI run. Rich still writes report symbols (e.g. the
        # unicode checkmark) through that stream, which raises
        # UnicodeEncodeError on those codepages. Force UTF-8 so reports
        # always render, regardless of how the process is invoked.
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass


@cli.command("check")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option(
    "--group",
    "group_filter",
    type=str,
    default=None,
    help="Run only rules in the specified group name (exact match).",
)
@click.option(
    "--rule",
    "rule_filter",
    multiple=True,
    type=str,
    help="Run only the named rule (exact match). Can be repeated.",
)
@click.option(
    "--quiet",
    "-q",
    "quiet",
    flag_value=True,
    default=None,
    help="Show only failures and warnings, suppress passing and skipped rules.",
)
@click.option(
    "--no-quiet",
    "quiet",
    flag_value=False,
    default=None,
    help="Show full output including passing and skipped rules.",
)
@click.option(
    "--strict",
    "strict",
    flag_value=True,
    default=None,
    help="Exit 1 when any rule warns, including patterns that match no modules.",
)
@click.option(
    "--no-strict",
    "strict",
    flag_value=False,
    default=None,
    help="Do not fail the run for warnings (overrides 'strict = true' in the config file).",
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json", "sarif"]),
    default="text",
    show_default=True,
    help="Output format.",
)
@click.option(
    "--cache",
    "cache",
    flag_value=True,
    default=None,
    help="Use import graph cache.",
)
@click.option(
    "--no-cache",
    "cache",
    flag_value=False,
    default=None,
    help="Force a fresh import graph rebuild and ignore any cached graph.",
)
@click.option(
    "--write-baseline",
    "write_baseline_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Write current violations to a baseline JSON file.",
)
@click.option(
    "--baseline",
    "baseline_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Load baseline JSON and suppress matching existing violations.",
)
@click.option(
    "--exclude",
    "exclude_patterns",
    type=str,
    multiple=True,
    help="Exclude path pattern from analysis (repeatable). Example: --exclude /vendor/",
)
@click.option(
    "--workers",
    type=click.IntRange(1),
    default=None,
    help="Number of worker threads for running rules.",
)
@click.option(
    "--changed-from",
    "changed_from",
    type=str,
    default=None,
    help=(
        "Limit reported violations to files changed since the branch left the given "
        "ref (branch or SHA), including uncommitted and untracked files."
    ),
)
@click.option(
    "--github-annotations",
    is_flag=True,
    default=False,
    help="Emit GitHub Actions inline PR annotations for violations.",
)
@click.option(
    "--record-trend",
    "record_trend_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help=(
        "Append this run's violation counts as one record to a JSON Lines "
        "trend history file. View it with `archetype trend <file>`."
    ),
)
@click.pass_context
def check(
    ctx: click.Context,
    path: Path,
    group_filter: str | None,
    rule_filter: tuple[str, ...],
    quiet: bool | None,
    strict: bool | None,
    output_format: str,
    cache: bool | None,
    write_baseline_path: Path | None,
    baseline_path: Path | None,
    exclude_patterns: tuple[str, ...],
    workers: int | None,
    changed_from: str | None,
    github_annotations: bool,
    record_trend_path: Path | None,
) -> None:
    """Run architecture rules on a project.

    Checks the project's import graph against the rules in architecture.py.
    """
    project_path = path.resolve()
    architecture_file = project_path / "architecture.py"

    if not architecture_file.is_file():
        click.echo(
            f"Error: architecture.py not found. Looked for: {architecture_file}",
            err=True,
        )
        # The path as typed, so the command can be copied as it is.
        path_argument = f'"{path}"' if " " in str(path) else str(path)
        click.echo(
            f"Create one with: archetype init {path_argument} --infer (rules inferred "
            f"from your existing imports), or archetype init {path_argument} for a starter file.",
            err=True,
        )
        raise SystemExit(1)

    registry.clear()
    src_root = detect_src_root(project_path)
    try:
        config = load_check_config(project_path)
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    def _resolved_value(name: str, cli_value: T, config_value: T | None) -> T:
        if (
            ctx.get_parameter_source(name) == ParameterSource.DEFAULT
            and config_value is not None
        ):
            return config_value
        return cli_value

    effective_output_format = _resolved_value("output_format", output_format, config.output_format)
    effective_quiet = _resolved_value("quiet", quiet, config.quiet)
    effective_strict = _resolved_value("strict", strict, config.strict)
    effective_group_filter = _resolved_value("group_filter", group_filter, config.group_filter)
    effective_cache = _resolved_value("cache", cache, config.cache)
    effective_workers = _resolved_value("workers", workers, config.workers)

    effective_excludes: list[str]
    if (
        ctx.get_parameter_source("exclude_patterns") == ParameterSource.DEFAULT
        and config.exclude_patterns is not None
    ):
        effective_excludes = list(config.exclude_patterns)
    else:
        effective_excludes = list(exclude_patterns)

    use_cache = True if effective_cache is None else effective_cache
    effective_packages = resolve_packages(project_path, config.packages or [])
    try:
        loaded_project = load_project(
            project_path,
            src_root=src_root,
            no_cache=not use_cache,
            exclude_patterns=effective_excludes,
            include_type_checking=bool(config.include_type_checking_imports),
            packages=effective_packages,
        )
    except ImportGraphBuildError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    # Fail rather than pass vacuously when the code imports its own modules
    # from a different root than the one analyzed: those imports resolve to
    # nothing, so every rule would pass without seeing them.
    loaded_graph = getattr(loaded_project, "graph", None)
    if loaded_graph is not None:
        try:
            require_modules(loaded_graph, project_path, effective_packages)
        except ImportGraphBuildError as exc:
            click.echo(f"Error: {exc}", err=True)
            raise SystemExit(1) from exc
    coverage = scope_coverage(loaded_graph) if loaded_graph is not None else None
    coverage_warned = _warn_about_skipped_code(
        coverage, project_path, exclude_patterns=effective_excludes, packages=effective_packages
    )
    if coverage is not None and coverage.is_blocking:
        raise SystemExit(1)

    _exec_architecture_file(project_path, architecture_file)
    warn_unknown_rule_policies(
        config, (getattr(func, "_rule_name", func.__name__) for func in registry.rules)
    )

    if rule_filter:
        available = [getattr(func, "_rule_name", func.__name__) for func in registry.rules]
        unknown = [name for name in rule_filter if name not in available]
        if unknown:
            click.echo(
                f"Error: unknown rule {', '.join(repr(name) for name in unknown)}. "
                f"Available rules: {', '.join(available) or '(none)'}.",
                err=True,
            )
            raise SystemExit(1)
    # Fail rather than pass vacuously when --group names no registered
    # group: a typo in a CI command must not look like a pass.
    if effective_group_filter is not None and effective_group_filter not in registry.groups:
        available = ", ".join(registry.groups) if registry.groups else "none"
        click.echo(
            f"Error: no rules in group '{effective_group_filter}'. "
            f"Available groups: {available}.",
            err=True,
        )
        raise SystemExit(1)

    results = registry.run_all(
        group_filter=effective_group_filter,
        workers=effective_workers or 1,
        rule_policies=config.rule_policies,
        rule_filter=rule_filter,
    )
    if rule_filter and effective_group_filter is not None and not results:
        click.echo(
            f"Error: no rules match both group '{effective_group_filter}' "
            f"and rule {', '.join(repr(name) for name in rule_filter)}.",
            err=True,
        )
        raise SystemExit(1)

    # Fail rather than pass vacuously when architecture.py registered no rules
    if effective_group_filter is None and not registry.rules and not results:
        click.echo("Warning: architecture.py defines no rules.", err=True)
        raise SystemExit(1)
    violation_counts = _count_violations(results)

    if write_baseline_path is not None:
        payload = build_baseline_payload(results, project_root=project_path)
        try:
            write_baseline(write_baseline_path.resolve(), payload)
        except OSError as exc:
            click.echo(f"Error: failed to write baseline {write_baseline_path}: {exc}", err=True)
            raise SystemExit(1) from exc

    if baseline_path is not None:
        try:
            baseline_counter = load_baseline(baseline_path.resolve())
        except (OSError, ValueError) as exc:
            click.echo(f"Error: {exc}", err=True)
            raise SystemExit(1) from exc
        violation_counts = apply_baseline(
            results,
            baseline_counter=baseline_counter,
            project_root=project_path,
        )

    scope_metadata: dict[str, object] | None = None
    if changed_from is not None:
        try:
            changed_files = get_files_changed_from(
                changed_from,
                project_path,
                exclude_patterns=effective_excludes,
            )
        except (FileNotFoundError, OSError, subprocess.CalledProcessError) as exc:
            headline, *hints = _changed_from_error(changed_from, exc)
            click.echo(f"Error: {headline}", err=True)
            for hint in hints:
                click.echo(hint, err=True)
            raise SystemExit(1) from exc
        changed_files = filter_excluded_paths(
            changed_files,
            project_root=project_path,
            exclude_patterns=effective_excludes,
        )

        _scope_results_to_changed_files(
            results,
            changed_files=changed_files,
            project_root=project_path,
        )
        violation_counts = _count_violations(results)
        scope_metadata = {
            "mode": "changed-files",
            "changed_from": changed_from,
            "changed_files_count": len(changed_files),
            "changed_files": sorted(
                changed_path.relative_to(project_path.resolve()).as_posix()
                if changed_path.is_relative_to(project_path.resolve())
                else changed_path.as_posix()
                for changed_path in changed_files
            ),
        }
    failed = sum(
        1
        for result in results
        if (not result.passed and not result.warned) or result.timed_out
    )
    warned = sum(1 for result in results if result.warned)
    repository_root = get_repository_root(project_path)
    # When no enclosing worktree differs from the project, retain the
    # existing report and ownership paths.
    nested_repository_root = repository_root if repository_root != project_path else None
    codeowners = load_codeowners(project_path, repository_root=nested_repository_root)
    if record_trend_path is not None:
        entry = build_trend_entry(results, violation_counts)
        try:
            append_trend_entry(record_trend_path.resolve(), entry)
        except OSError as exc:
            click.echo(
                f"Error: failed to record trend to {record_trend_path}: {exc}", err=True
            )
            raise SystemExit(1) from exc
    if effective_output_format == "json":
        click.echo(
            json.dumps(
                format_results_json(
                    results,
                    violation_counts=violation_counts,
                    scope=scope_metadata,
                    codeowners=codeowners,
                    project_root=project_path,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif effective_output_format == "sarif":
        click.echo(
            json.dumps(
                format_results_sarif(
                    results,
                    project_root=project_path,
                    repository_root=nested_repository_root,
                    scope=scope_metadata,
                    codeowners=codeowners,
                ),
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        if scope_metadata is not None:
            click.echo(
                f"Scope: changed-files mode from '{changed_from}' "
                f"({scope_metadata['changed_files_count']} changed Python files)"
            )
        print_results(results, quiet=bool(effective_quiet), codeowners=codeowners)

    if github_annotations:
        for annotation in format_github_annotations(
            results,
            project_root=project_path,
            repository_root=nested_repository_root,
            codeowners=codeowners,
        ):
            click.echo(annotation, err=True)
    raise SystemExit(
        1 if failed or (effective_strict and (warned or coverage_warned)) else 0
    )


def _exec_architecture_file(project_path: Path, architecture_file: Path) -> None:
    """Run architecture.py so its rules register. Exits with an error if it fails."""
    module_name = f"_archetype_user_architecture_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(module_name, architecture_file)
    if spec is None or spec.loader is None:
        click.echo(
            f"Error: could not load architecture module from: {architecture_file}",
            err=True,
        )
        raise SystemExit(1)

    module = importlib.util.module_from_spec(spec)
    original_sys_path = list(sys.path)
    original_dont_write_bytecode = sys.dont_write_bytecode
    try:
        sys.path.insert(0, str(project_path))
        # A check reads the project: leave no __pycache__ beside architecture.py
        # (or beside the project modules it imports).
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, SyntaxError) and _is_rules_file_error(exc, architecture_file):
            message = format_rules_syntax_error(architecture_file, exc)
        else:
            message = (
                f"failed to import architecture.py from {architecture_file}"
                f"{_describe_rules_file_error(exc, architecture_file)}"
            )
        click.echo(f"Error: {message}", err=True)
        raise SystemExit(1) from exc
    finally:
        sys.path = original_sys_path
        sys.dont_write_bytecode = original_dont_write_bytecode


def _config_source(project_path: Path) -> str:
    if (project_path / "archetype.toml").is_file():
        return "archetype.toml"
    pyproject_path = project_path / "pyproject.toml"
    if not pyproject_path.is_file():
        return "none"
    try:
        import tomllib

        pyproject_payload = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return "pyproject.toml (invalid)"
    tool = pyproject_payload.get("tool")
    if isinstance(tool, dict) and isinstance(tool.get("archetype"), dict):
        return "pyproject.toml [tool.archetype]"
    return "none"


def _analysis_root(project_path: Path) -> Path:
    return detect_src_root(project_path) or project_path


def _relative_or_absolute(path: Path, root: Path) -> str:
    resolved_path = path.resolve()
    resolved_root = root.resolve()
    try:
        return resolved_path.relative_to(resolved_root).as_posix()
    except ValueError:
        return resolved_path.as_posix()


@cli.command("doctor")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
def doctor(path: Path) -> None:
    """Inspect detected project structure.

    Reports the layout, packages, config, and cache Archetype detects
    about a project.
    """
    project_path = path.resolve()
    try:
        config = load_check_config(project_path)
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    effective_excludes = config.exclude_patterns or []
    effective_packages = resolve_packages(project_path, config.packages or [])
    structure = detect_project_structure(
        project_path, include_namespace=True,
        exclude_patterns=effective_excludes, packages=effective_packages,
    )
    analysis_root = _analysis_root(project_path)
    package_roots = discover_package_roots(
        project_path,
        exclude_patterns=effective_excludes,
        packages=effective_packages or None,
    )
    try:
        graph = build_import_graph(
            analysis_root,
            exclude_patterns=effective_excludes,
            packages=effective_packages,
            **(
                {"project_root_override": project_path}
                if analysis_root != project_path
                else {}
            ),
        )
    except ImportGraphBuildError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc
    current_signatures = compute_file_signatures(
        project_path,
        exclude_patterns=effective_excludes,
        packages=effective_packages,
    )
    _cached_graph, cached_signatures = load_cached_graph(project_path)
    cache_path = get_cache_path(project_path)
    if cached_signatures is None:
        cache_status = "missing"
    elif is_cache_valid(cached_signatures, current_signatures):
        cache_status = "valid"
    else:
        cache_status = "stale"

    click.echo("Archetype doctor")
    click.echo("================")
    click.echo(f"Project: {project_path}")
    click.echo(
        "architecture.py: "
        + ("found" if (project_path / "architecture.py").is_file() else "missing")
    )
    click.echo(f"Config: {_config_source(project_path)}")
    scope_label = ", ".join(effective_packages) if effective_packages else "not restricted"
    click.echo(f"Scope: {scope_label}")
    left_out = [
        name
        for name in top_level_modules_out_of_scope(project_path, effective_packages)
        if not is_path_excluded(project_path / name, project_path, effective_excludes)
    ]
    if left_out:
        click.echo(f"Left out of scope: {', '.join(left_out)}")
    unanalyzed = unanalyzed_packages(
        project_path, exclude_patterns=effective_excludes, packages=effective_packages
    )
    if unanalyzed:
        click.echo(f"Not analyzed: {', '.join(unanalyzed)}")
    click.echo(f"Layout: {structure.get('layout')}")
    doctor_candidates = package_candidates(structure)
    package_note = (
        f" (largest of {len(doctor_candidates)} top-level packages: "
        f"{', '.join(doctor_candidates[:6])}{', ...' if len(doctor_candidates) > 6 else ''})"
        if len(doctor_candidates) > 1
        else ""
    )
    click.echo(f"Package: {structure.get('top_level_package') or 'not detected'}{package_note}")
    click.echo(f"Analysis root: {_relative_or_absolute(analysis_root, project_path)}")
    click.echo(f"Python files: {structure.get('total_python_files')}")
    click.echo(f"Modules discovered: {graph.number_of_nodes()}")
    click.echo(f"Import edges discovered: {graph.number_of_edges()}")
    coverage = scope_coverage(graph)
    click.echo(f"Unresolved own imports: {coverage.missed}")
    if not coverage.is_complete:
        for line in format_scope_coverage(coverage, project_path):
            click.echo(f"  {line}")
    if coverage.duplicates:
        click.echo(f"Duplicate module names: {len(coverage.duplicates)}")
        for line in format_duplicate_modules(coverage.duplicates, project_path):
            click.echo(f"  {line}")
    click.echo(f"Cache: {cache_status} ({_relative_or_absolute(cache_path, project_path)})")

    click.echo("Excludes:")
    if effective_excludes:
        for pattern in effective_excludes:
            click.echo(f"  - {pattern}")
    else:
        click.echo("  - none")

    click.echo("Package roots:")
    for package_root in package_roots:
        click.echo(f"  - {_relative_or_absolute(package_root, project_path)}")

    detected_layers = list(structure.get("detected_layers", []))
    click.echo("Detected layers:")
    if detected_layers:
        for layer in detected_layers:
            click.echo(f"  - {layer}")
    else:
        click.echo("  - none")

    internal_paths = list(structure.get("internal_paths", []))
    click.echo("Internal packages:")
    if internal_paths:
        for internal_path in internal_paths:
            click.echo(f"  - {internal_path}")
    else:
        click.echo("  - none")
    raise SystemExit(0)


@cli.command("graph")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["mermaid", "json", "dot", "html"]),
    default="mermaid",
    show_default=True,
    help="Graph output format. html is one self-contained page that works offline.",
)
@click.option(
    "--exclude",
    "exclude_patterns",
    type=str,
    multiple=True,
    help="Exclude path pattern from analysis (repeatable).",
)
@click.option(
    "--focus",
    "focus_patterns",
    type=str,
    multiple=True,
    metavar="PATTERN",
    help="Show only modules matching PATTERN and their neighbours (repeatable).",
)
@click.option(
    "--depth",
    type=click.IntRange(min=0),
    default=None,
    help="With --focus: how many imports away to follow, in both directions.  [default: 1]",
)
@click.option(
    "--collapse-to",
    "collapse_to",
    type=click.IntRange(min=1),
    default=None,
    metavar="N",
    help="Merge modules into packages N names deep, with import counts on the edges.",
)
@click.option(
    "--highlight-violations",
    is_flag=True,
    default=False,
    help="Run the rules in architecture.py and colour the imports that break them.",
)
def graph(
    path: Path,
    output_format: str,
    exclude_patterns: tuple[str, ...],
    focus_patterns: tuple[str, ...],
    depth: int | None,
    collapse_to: int | None,
    highlight_violations: bool,
) -> None:
    """Export the discovered local import graph.

    File paths in the export are relative to the project folder. Use
    --focus and --collapse-to to keep large graphs readable.
    """
    if depth is not None and not focus_patterns:
        click.echo("Error: --depth only works with --focus.", err=True)
        raise SystemExit(2)

    project_path = path.resolve()
    try:
        config = load_check_config(project_path)
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    effective_excludes = list(exclude_patterns) or list(config.exclude_patterns or [])
    effective_packages = resolve_packages(project_path, config.packages or [])
    try:
        graph_root = _analysis_root(project_path)
        import_graph = build_import_graph(
            graph_root,
            exclude_patterns=effective_excludes,
            packages=effective_packages,
            **(
                {"project_root_override": project_path}
                if graph_root != project_path
                else {}
            ),
        )
    except ImportGraphBuildError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    import_graph = graph_export.relative_paths(import_graph, project_path)
    if highlight_violations:
        violations = _graph_rule_violations(project_path, config, effective_excludes)
        import_graph = graph_export.mark_violations(
            import_graph, graph_export.violation_edges(import_graph, violations)
        )
    try:
        if focus_patterns:
            import_graph = graph_export.focus(
                import_graph, focus_patterns, 1 if depth is None else depth
            )
        if collapse_to is not None:
            import_graph = graph_export.collapse(import_graph, collapse_to)
    except graph_export.GraphExportError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    if output_format == "json":
        click.echo(graph_export.dumps_json(import_graph, with_violations=highlight_violations))
    elif output_format == "dot":
        click.echo(graph_export.format_dot(import_graph))
    elif output_format == "html":
        click.echo(
            graph_export.format_html(import_graph, title=f"Import graph: {project_path.name}")
        )
    else:
        click.echo(graph_export.format_mermaid(import_graph))
    raise SystemExit(0)


def _graph_rule_violations(project_path: Path, config, exclude_patterns: list[str]) -> list[Violation]:
    """Run architecture.py's rules for ``graph --highlight-violations``."""
    architecture_file = project_path / "architecture.py"
    if not architecture_file.is_file():
        click.echo(
            "Error: --highlight-violations needs architecture.py. "
            f"Looked for: {architecture_file}",
            err=True,
        )
        raise SystemExit(1)

    registry.clear()
    src_root = detect_src_root(project_path)
    try:
        load_project(
            project_path,
            src_root=src_root,
            no_cache=not (True if config.cache is None else config.cache),
            exclude_patterns=exclude_patterns,
            include_type_checking=bool(config.include_type_checking_imports),
        )
    except ImportGraphBuildError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc
    _exec_architecture_file(project_path, architecture_file)
    results = registry.run_all(
        workers=config.workers or 1,
        rule_policies=config.rule_policies,
    )
    return [violation for result in results for violation in result.violations]


@cli.command("trend")
@click.argument(
    "path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--format",
    "output_format",
    type=click.Choice(["text", "json"]),
    default="text",
    show_default=True,
    help="Trend report output format.",
)
def trend(path: Path, output_format: str) -> None:
    """Show violation counts recorded over time.

    Counts are recorded by `archetype check --record-trend`.
    """
    try:
        entries = load_trend_entries(path.resolve())
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    if output_format == "json":
        click.echo(json.dumps(entries, ensure_ascii=False, indent=2))
    else:
        click.echo(format_trend_text(entries))
    raise SystemExit(0)


def _short_module(module_name: str, scope: str) -> str:
    if scope and module_name.startswith(f"{scope}."):
        return module_name[len(scope) + 1 :]
    return module_name


def _echo_inference_summary(inference: Inference) -> None:
    scope = inference.scope

    def short(names: list[str]) -> list[str]:
        return [_short_module(name, scope) for name in names]

    subject = scope or "project"
    module_noun = "module" if inference.module_count == 1 else "modules"
    import_noun = "import" if inference.import_count == 1 else "imports"
    click.echo(
        f"\nAnalyzed {subject}: {inference.module_count} {module_noun}, "
        f"{inference.import_count} internal {import_noun}, "
        f"{len(inference.components)} top-level components.\n"
    )

    rows: list[tuple[str, str]] = []
    if inference.layers:
        layers_text = " → ".join(short(inference.layers))
    elif inference.rejected_layers:
        layers_text = (
            f"none proposed ({inference.rejected_upward} imports go against the best order found)"
        )
    else:
        layers_text = "none found"
    rows.append(("Layers", layers_text))
    if inference.shared:
        rows.append(("Shared", ", ".join(short(inference.shared))))
    if inference.layers_leaky and len(inference.enforced_layers) >= 2:
        rows.append(("Enforced", " → ".join(short(inference.enforced_layers))))
    rows.append(
        (
            "Independent",
            ", ".join(short(inference.independent)) if inference.independent else "none found",
        )
    )
    if inference.protected:
        protected = [
            _short_module(name, scope) + (" (already leaking)" if leaking else "")
            for name, _parent, leaking in inference.protected
        ]
        rows.append(("Protected", ", ".join(protected)))
    if inference.cycles:
        places = "1 place" if len(inference.cycles) == 1 else f"{len(inference.cycles)} places"
        lazy = inference.lazy_only_cycles
        if lazy:
            if len(inference.cycles) == 1:
                which = ""
            elif lazy == len(inference.cycles):
                which = "all "
            else:
                which = f"{lazy} "
            places += f", {which}only through imports inside functions"
        rows.append(("Cycles", f"found in {places} (added as a warning)"))
    else:
        rows.append(("Cycles", "none ✓"))
    if inference.tangled:
        rows.append(
            (
                "Tangled",
                "; ".join(summarize_names(short(members), " ↔ ") for members in inference.tangled),
            )
        )
    if inference.leaks:
        leaks = [
            f"{_short_module(leak.source, scope)} → {_short_module(leak.target, scope)}"
            f" ({leak.count}×)"
            for leak in inference.leaks
        ]
        rows.append(("Possible leaks", ", ".join(leaks)))

    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        click.echo(f"  {label.ljust(width)}  {value}")
    if inference.facade_importers:
        count = len(inference.facade_importers)
        noun = "module imports" if count == 1 else "modules import"
        click.echo(
            f"\n  Note: {count} {noun} the {scope} package itself, which hides what they "
            "use from import rules."
        )
    if inference.leaks_set_aside:
        count = inference.leaks_set_aside
        noun, verb = ("import closes", "looks") if count == 1 else ("imports close", "look")
        click.echo(
            f"\n  Note: {count} more {noun} a loop between packages but {verb} deliberate"
            " or ambiguous\n  (inside functions, from entry points or modules that wire"
            " packages together),\n  so no leak rule was written for them."
            " See https://archetype-py.com/rules/#possible-leaks"
        )


@cli.command("init")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option(
    "--infer",
    is_flag=True,
    default=False,
    help=(
        "Analyze the current import graph and generate rules that already pass: "
        "layers, independent packages, protected internals, and cycle checks."
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Print the generated architecture.py to stdout instead of writing it.",
)
def init(path: Path, infer: bool, dry_run: bool) -> None:
    """Generate a starter architecture.py file.

    Detects the project structure, or infers rules from the existing
    import graph with --infer.
    """
    project_path = path.resolve()
    display_path = str(path)
    display_arch_path = (
        "./architecture.py"
        if display_path in {".", ""}
        else f"{display_path.rstrip('/')}/architecture.py"
    )

    if infer:
        try:
            inferred = build_inferred_architecture(project_path)
        except ValueError as exc:
            click.echo(f"Error: {exc}", err=True)
            raise SystemExit(1) from exc
        inference = inferred.inference
        if not inference.module_count:
            click.echo(
                "Error: no Python modules found to analyze. Run this from the project "
                "root, or pass the path to it.",
                err=True,
            )
            raise SystemExit(1)
        config = load_check_config(project_path)
        _warn_about_skipped_code(
            inferred.coverage,
            project_path,
            exclude_patterns=list(config.exclude_patterns or []),
            packages=resolve_packages(project_path, config.packages or []),
        )
        if inference.outside_scope:
            not_covered = summarize_names(inference.outside_scope, ", ")
            click.echo(
                f"Note: the rules only cover {inference.scope}. Not covered: {not_covered}.",
                err=True,
            )
        if dry_run:
            click.echo(inferred.content, nl=False)
            raise SystemExit(0)

        existing_file = find_existing_architecture_py(project_path)
        if existing_file is not None:
            click.echo(f"architecture.py already exists at {display_arch_path}")
            if not click.confirm("Overwrite?", default=False):
                click.echo("\nExisting file kept unchanged.")
                click.echo(f"Tip: preview the inferred rules with archetype init {path} --infer --dry-run")
                raise SystemExit(0)
            existing_file.unlink()

        _echo_inference_summary(inference)
        write_architecture_py(project_path, inferred.content)

        rule_count = len(inferred.results)
        warned = [result for result in inferred.results if result.warned]
        rule_noun = "rule" if rule_count == 1 else "rules"
        if warned:
            warn_noun = "warning" if len(warned) == 1 else "warnings"
            status = (
                f"no failures today, {len(warned)} {warn_noun} pointing at "
                "problems that already exist"
            )
        else:
            status = "all passing today"
        click.echo(f"\nWrote {display_arch_path}: {rule_count} {rule_noun}, {status}.")
        click.echo(f"Run archetype check {path} to see them.")
        raise SystemExit(0)

    try:
        config = load_check_config(project_path)
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc
    structure = detect_project_structure(
        project_path, include_namespace=True,
        exclude_patterns=config.exclude_patterns,
        packages=resolve_packages(project_path, config.packages or []),
    )
    if dry_run:
        click.echo(generate_architecture_py(structure), nl=False)
        raise SystemExit(0)

    existing_file = find_existing_architecture_py(project_path)
    if existing_file is not None:
        click.echo(f"architecture.py already exists at {display_arch_path}")
        if not click.confirm("Overwrite?", default=False):
            click.echo("\nExisting file kept unchanged.")
            raise SystemExit(0)
        existing_file.unlink()

    click.echo("\nDetected project structure:")
    layout = structure.get("layout")
    package_name = structure.get("top_level_package")
    if layout == "src" and isinstance(package_name, str):
        click.echo(f"  Layout:  src (src/{package_name})")
    elif layout == "flat" and isinstance(package_name, str):
        click.echo(f"  Layout:  flat ({package_name}/)")
    elif layout == "namespace" and isinstance(package_name, str):
        click.echo(f"  Layout:  namespace ({package_name})")
    else:
        click.echo("  Layout:  unknown")
    click.echo(f"  Package: {package_name if package_name is not None else 'not detected'}")
    candidates = package_candidates(structure)
    if len(candidates) > 1:
        click.echo(
            f"  Note: {len(candidates)} top-level packages found ({', '.join(candidates[:6])}"
            f"{', ...' if len(candidates) > 6 else ''}); the starter rules use the largest, "
            f"{package_name}. Edit them if your code lives elsewhere."
        )

    detected_layers = list(structure.get("detected_layers", []))
    if detected_layers:
        click.echo(f"  Layers:  {' → '.join(detected_layers)}")
    else:
        click.echo("  Layers:  none detected")

    internal_paths = list(structure.get("internal_paths", []))
    if internal_paths:
        click.echo(f"  Internal packages: {', '.join(internal_paths)}")
    else:
        click.echo("  Internal packages: none detected")

    if package_name is None:
        click.echo(
            "\nWarning: project structure could not be auto-detected; "
            "the generated file will contain placeholder rules."
        )

    click.echo("\nGenerating architecture.py...\n")

    content = generate_architecture_py(structure)
    write_architecture_py(project_path, content)

    click.echo(f"architecture.py created at {display_arch_path}")
    click.echo(f"Run archetype check {path} to see results.")
    click.echo(
        f"Tip: archetype init {path} --infer generates rules from your existing "
        "import graph instead."
    )
    raise SystemExit(0)


def _complete_template_names(
    ctx: click.Context, param: click.Parameter, incomplete: str
) -> list[CompletionItem]:
    return [
        CompletionItem(template.name, help=template.summary)
        for template in templates.TEMPLATES
        if template.name.startswith(incomplete)
    ]


def _echo_template_list() -> None:
    width = max(len(template.name) for template in templates.TEMPLATES)
    click.echo("Available templates:\n")
    for template in templates.TEMPLATES:
        click.echo(f"  {template.name.ljust(width)}  {template.summary}")
    click.echo("\nDescribe one:  archetype add TEMPLATE --info")
    click.echo("Install one:   archetype add TEMPLATE [PATH]")


def _echo_template_info(template: templates.Template) -> None:
    click.echo(template.name)
    if template.aliases:
        click.echo(f"Aliases: {', '.join(template.aliases)}")
    click.echo(f"\n{template.summary}\n")
    for line in template.source.splitlines():
        if not line.startswith("#"):
            break
        click.echo(f"  {line[2:] if line.startswith('# ') else line[1:]}".rstrip())
    rules = template.rules()
    click.echo(f"\nRules ({len(rules)}):")
    for template_rule in rules:
        click.echo(f"  {template_rule.name}")
        if template_rule.description:
            click.echo(f"      {template_rule.description}")
    click.echo(
        f"\nmyapp stands for your package. Install with: archetype add {template.name} [PATH]"
    )


def _echo_template_results(
    results: list[RuleResult],
    path: Path,
    *,
    note_init_following: bool = False,
) -> None:
    failing = [result for result in results if not result.passed and not result.warned]
    warned = [result for result in results if result.warned]
    passing = len(results) - len(failing) - len(warned)
    summary = f"{passing} passing, {len(failing)} failing"
    if warned:
        summary += f", {len(warned)} warning{'s' if len(warned) != 1 else ''}"
    click.echo(f"\nChecked against your code: {summary}.")
    for result in [*failing, *warned]:
        label = "failing" if result in failing else "warning"
        if result.error is not None:
            detail = f"error: {result.error}"
        elif result.violations:
            count = len(result.violations)
            detail = f"{count} violation{'s' if count != 1 else ''}"
        else:
            detail = "; ".join(result.violation_context) or "see archetype check"
        click.echo(f"  {label}: {result.name} ({detail})")
    if failing:
        if note_init_following:
            click.echo(
                "Note: archetype also follows package __init__.py files above imported "
                "submodules, so indirect chains through __init__.py can fail even when "
                "import-linter passed."
            )
        click.echo(
            f"Run archetype check {path} to see each violation. Fix them, adjust the rules "
            "to your layout, or mark a rule @warn while you migrate."
        )
    else:
        click.echo(f"Run archetype check {path} to enforce them.")


@cli.command("add")
@click.argument(
    "template_name",
    metavar="TEMPLATE",
    required=False,
    shell_complete=_complete_template_names,
)
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option("--list", "list_only", is_flag=True, help="List the available templates.")
@click.option(
    "--info",
    is_flag=True,
    help="Describe TEMPLATE: the layout it expects and each rule. Writes nothing.",
)
@click.option(
    "--package",
    metavar="NAME",
    help="Package the rules apply to, such as myapp. Detected from PATH by default.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Print the rules that would be added instead of writing them.",
)
@click.option(
    "--force",
    is_flag=True,
    help=(
        "Replace TEMPLATE's block if it is already installed. Edits made inside "
        "that block are lost; rules outside it are kept."
    ),
)
@click.option(
    "--keep-missing",
    is_flag=True,
    help=(
        "Keep patterns that match no module in the project yet, instead of "
        "commenting them out. They warn until those modules exist."
    ),
)
def add(
    template_name: str | None,
    path: Path,
    list_only: bool,
    info: bool,
    package: str | None,
    dry_run: bool,
    force: bool,
    keep_missing: bool,
) -> None:
    """Add a curated rule set to architecture.py.

    Appends TEMPLATE's rules to PATH/architecture.py, creating the file if it
    does not exist. Rules already in the file are never changed: the template
    goes in its own marked block.

    \b
    Examples:
      archetype add --list                         See the templates
      archetype add django-best-practices --info   Show what a template enforces
      archetype add django-best-practices          Install it
      archetype add celery --dry-run               Preview the rules only
    """
    if list_only:
        _echo_template_list()
        raise SystemExit(0)
    if template_name is None:
        names = ", ".join(template.name for template in templates.TEMPLATES)
        raise click.UsageError(
            f"Missing TEMPLATE. Available: {names}. Run archetype add --list for details."
        )

    try:
        template = templates.get_template(template_name)
    except templates.UnknownTemplateError as exc:
        click.echo(f"Error: {exc}", err=True)
        click.echo("Run archetype add --list to see the available templates.", err=True)
        raise SystemExit(1) from exc

    if info:
        _echo_template_info(template)
        raise SystemExit(0)

    project_path = path.resolve()
    try:
        package_name = package or templates.detect_package(
            project_path, template, display_path=str(path)
        )
    except templates.TemplateError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc
    if package_name is None:
        click.echo(
            f"Error: could not detect a Python package in {path}. Pass the package the "
            f"rules should apply to: archetype add {template.name} {path} --package NAME",
            err=True,
        )
        raise SystemExit(1)

    app_warning = templates.django_app_as_package_warning(project_path, package_name, template)
    if app_warning is not None:
        click.echo(f"Warning: {app_warning}", err=True)
    try:
        templates.validate_package_name(package_name)
        graph, analysis_root = templates.load_graph(project_path)
    except (templates.TemplateError, ImportGraphBuildError) as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc
    if not find_matching_nodes(package_name, list(graph.nodes)):
        click.echo(
            f"Error: no modules of package '{package_name}' found in {path}. "
            "Pass the package that holds your code with --package NAME.",
            err=True,
        )
        raise SystemExit(1)

    rendered = templates.render_template(
        template, package_name, None if keep_missing else graph
    )
    if dry_run:
        click.echo(rendered.block, nl=False)
        raise SystemExit(0)

    architecture_file = project_path / templates.ARCHITECTURE_FILE
    display_file = (
        "./architecture.py"
        if str(path) in {".", ""}
        else f"{str(path).rstrip('/')}/architecture.py"
    )
    try:
        status = templates.install(architecture_file, rendered, force=force)
    except templates.TemplateAlreadyInstalledError as exc:
        click.echo(f"{template.name} is already installed in {display_file}; nothing changed.")
        click.echo(f"Use archetype add {template.name} --force to replace its block.")
        raise SystemExit(0) from exc
    except templates.TemplateError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    rule_count = len(template.rules()) - len(rendered.commented_out_rules)
    where = {
        "created": f"Created {display_file} with {template.name}",
        "appended": f"Added {template.name} to {display_file}, after your existing rules",
        "replaced": f"Replaced the {template.name} block in {display_file}",
    }[status]
    click.echo(
        f"{where}: {rule_count} rule{'s' if rule_count != 1 else ''} for package {package_name}."
    )
    if rendered.commented_out:
        count = len(rendered.commented_out)
        click.echo(
            f"Commented out {count} pattern{'s' if count != 1 else ''} that match nothing "
            "in this project yet; uncomment them when those modules exist:"
        )
        for pattern in rendered.commented_out:
            click.echo(f"  {pattern}")
    if rendered.commented_out_rules:
        count = len(rendered.commented_out_rules)
        click.echo(
            f"Commented out {count} rule{'s' if count != 1 else ''} with nothing to check "
            "in this project yet; uncomment them together with their patterns:"
        )
        for rule_name in rendered.commented_out_rules:
            click.echo(f"  {rule_name}")
    if rule_count == 0:
        click.echo(f"\n{template.name} has nothing to enforce yet: none of its rules is active.")
        raise SystemExit(0)

    results = templates.check_rendered(
        rendered, graph, analysis_root=analysis_root, project_root=project_path
    )
    _echo_template_results(results, path)
    raise SystemExit(0)


@cli.group("cache")
def cache_group() -> None:
    """Manage the saved import graph."""


@cache_group.command("clear")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
def cache_clear(path: Path) -> None:
    """Delete the saved import graph of the project at PATH.

    Deletes .archetype_cache/, or the project's folder inside
    ARCHETYPE_CACHE_DIR when that is set. A folder that archetype did not
    create, or that holds other files, is left as it is.
    """
    project_path = path.resolve()
    cache_dir = get_cache_dir(project_path)
    try:
        cleared = clear_cache(project_path)
    except CacheClearError as exc:
        click.echo(f"Error: cache not cleared: {exc}", err=True)
        raise SystemExit(1) from exc
    if cleared:
        click.echo(f"Deleted the cache: {cache_dir}")
    else:
        click.echo(f"No cache to clear: {cache_dir} does not exist.")


@cli.group("migrate")
def migrate_group() -> None:
    """Translate another tool's architecture rules into architecture.py."""


@migrate_group.command("import-linter")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option(
    "--config",
    "config_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help=(
        "The import-linter configuration file to read. By default, the first of "
        f"{', '.join(migrate.CONFIG_FILES)} in PATH that configures import-linter, "
        "as import-linter itself picks."
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Print the generated architecture.py instead of writing it.",
)
def migrate_import_linter(path: Path, config_file: Path | None, dry_run: bool) -> None:
    """Write architecture.py from import-linter contracts.

    Each contract becomes a rule named after it, or a group of rules when it
    needs several checks; its ignored_imports become Allow exceptions. A
    contract with no archetype equivalent is kept as a comment that says why.
    The new rules then run once against your code.

    \b
    Examples:
      archetype migrate import-linter                      Read the config in .
      archetype migrate import-linter --dry-run            Preview the rules only
      archetype migrate import-linter --config ci.ini      Read another file
    """
    try:
        migration = migrate.migrate_import_linter(path, config_file)
    except (migrate.MigrationError, ImportGraphBuildError) as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    if dry_run:
        click.echo(migration.content, nl=False)
        raise SystemExit(0)

    project_path = path.resolve()
    display_file = (
        "./architecture.py"
        if str(path) in {".", ""}
        else f"{str(path).rstrip('/')}/architecture.py"
    )
    existing_file = find_existing_architecture_py(project_path)
    if existing_file is not None:
        click.echo(f"architecture.py already exists at {display_file}")
        if not click.confirm("Overwrite?", default=False):
            click.echo("\nExisting file kept unchanged.")
            click.echo(f"Tip: preview the rules with archetype migrate import-linter {path} --dry-run")
            raise SystemExit(0)
        existing_file.unlink()
    write_architecture_py(project_path, migration.content)

    contract_count = len(migration.config.contracts)
    rule_count = len(migration.rule_names)
    click.echo(
        f"Read {contract_count} import-linter contract{'s' if contract_count != 1 else ''} "
        f"from {migration.config.path.name}."
    )
    translated = migration.contract_count
    click.echo(
        f"Wrote {display_file}: {rule_count} rule{'s' if rule_count != 1 else ''} "
        f"for {translated} contract{'s' if translated != 1 else ''}."
    )
    if migration.skipped:
        click.echo(
            f"\nNot translated ({len(migration.skipped)}), kept as comments in the file:"
        )
        for label, reason in migration.skipped:
            click.echo(f"  {label}: {reason}")
    if migration.notes:
        click.echo("\nDifferences from import-linter, noted in the file:")
        for rule_name, note in migration.notes:
            click.echo(f"  {rule_name}: {note}")
    if migration.missing_root_packages:
        click.echo(
            f"\nNote: root package {', '.join(migration.missing_root_packages)} has no "
            f"module in {path}. Run archetype doctor {path} to see what archetype checks."
        )
    if migration.type_checking_differs:
        click.echo(
            "\nNote: import-linter also checked imports under `if TYPE_CHECKING:`. "
            "archetype skips them; set include_type_checking_imports = true to check them."
        )

    _echo_template_results(
        migrate.check_migration(migration, project_path),
        path,
        note_init_following=True,
    )
    raise SystemExit(0)


@cli.command("install-hook")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
def install_hook(path: Path) -> None:
    """Install a git pre-commit hook.

    Installs an Archetype-managed hook that runs `archetype check` on that folder.
    Run it once per project to check several projects of one repository.
    """
    target = path.resolve()
    try:
        repo_root, hook_path = _resolve_git_hook_paths(target)
        check_argument = _hook_check_argument(target, repo_root)
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1) from exc

    try:
        hook_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        click.echo(f"Error: unable to create hooks directory '{hook_path.parent}': {exc}", err=True)
        raise SystemExit(1) from exc

    existing: str | None = None
    if hook_path.exists():
        try:
            existing = hook_path.read_text(encoding="utf-8")
        except OSError as exc:
            click.echo(f"Error: unable to read existing hook '{hook_path}': {exc}", err=True)
            raise SystemExit(1) from exc

    content, status = _render_pre_commit_hook(existing, check_argument)
    if status != "unchanged":
        try:
            hook_path.write_text(content, encoding="utf-8", newline="\n")
            hook_path.chmod(hook_path.stat().st_mode | 0o111)
        except OSError as exc:
            click.echo(f"Error: unable to write hook '{hook_path}': {exc}", err=True)
            raise SystemExit(1) from exc

    if status == "created":
        click.echo(f"Installed pre-commit hook at {hook_path}")
    elif status == "updated":
        click.echo(f"Updated Archetype block in pre-commit hook at {hook_path}")
    elif status == "appended":
        click.echo(f"Appended Archetype block to existing pre-commit hook at {hook_path}")
    else:
        click.echo(f"Archetype pre-commit hook already installed at {hook_path}")
    click.echo(f"Hook command: archetype check {target}")
    raise SystemExit(0)


def _detect_shell() -> str | None:
    shell_path = os.environ.get("SHELL")
    if not shell_path:
        return None
    # .stem (not .name) so Git Bash/MSYS on Windows, where $SHELL is
    # something like /usr/bin/bash.exe, still resolves to "bash".
    return Path(shell_path).stem


@cli.command("completion")
@click.argument("shell", required=False, type=click.Choice(["bash", "zsh", "fish"]))
def completion(shell: str | None) -> None:
    """Print a shell completion script.

    Prints a script for SHELL, auto-detected if omitted.

    \b
    Enable it by evaluating the script in your shell's startup file:
        eval "$(archetype completion bash)"    # ~/.bashrc
        eval "$(archetype completion zsh)"     # ~/.zshrc
        archetype completion fish | source     # ~/.config/fish/config.fish

    \b
    Or generate it directly for the current session:
        eval "$(_ARCHETYPE_COMPLETE=bash_source archetype)"
    """
    resolved_shell = shell or _detect_shell()
    if resolved_shell is None:
        click.echo(
            "Error: could not detect your shell (no SHELL environment variable). "
            "Specify one explicitly: archetype completion {bash|zsh|fish}",
            err=True,
        )
        raise SystemExit(1)

    completion_class = get_completion_class(resolved_shell)
    if completion_class is None:
        click.echo(
            f"Error: unsupported shell '{resolved_shell}'. "
            "Supported shells: bash, zsh, fish.",
            err=True,
        )
        raise SystemExit(1)
    complete = completion_class(cli, {}, "archetype", "_ARCHETYPE_COMPLETE")
    click.echo(complete.source())

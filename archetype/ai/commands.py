"""Click commands for Archetype's optional AI-assisted features."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import click

from archetype.ai.client import LLMClient
from archetype.ai.config import (
    VALID_FAIL_ON,
    load_ai_config,
    mask_api_key,
    save_user_ai_config,
    user_config_path,
    with_overrides,
)
from archetype.ai.errors import AIConfigError, AIError, AIRequestError, AIResponseError
from archetype.ai.interview import (
    draft_rule_with_ai,
    generate_rules,
    interactive_answers,
    load_answers,
    render_answers_template,
    render_architecture,
    render_fragment,
    summarize_validation,
    validate_generated_source,
)
from archetype.ai.review import (
    build_review_context,
    format_review_text,
    load_standards,
    run_review,
    should_fail,
)
from archetype.config import load_check_config
from archetype.init import detect_project_structure

_FULL_DRAFT_IMPORTS = "\n".join(
    [
        "from archetype import escalate, group, imports, rule, since, skip, warn",
        "from archetype.rules import (",
        "    classes_in,",
        "    deprecated,",
        "    functions_in,",
        "    independent,",
        "    layers,",
        "    module,",
        "    no_cycles,",
        "    public_api,",
        ")",
    ]
)


def _fail(message: str, code: int = 1) -> None:
    click.echo(f"Error: {message}", err=True)
    raise SystemExit(code)


def _load_config(project_path: Path, *, overrides: dict[str, object] | None = None):
    try:
        return load_ai_config(project_path, overrides=overrides)
    except AIConfigError as exc:
        _fail(str(exc))


def _require_ready(config) -> None:
    if not config.enabled:
        _fail(
            "AI features are disabled for this project.\n"
            "Enable them with `archetype ai setup`, or set "
            "ARCHETYPE_AI_ENABLED=true."
        )
    if not config.api_key:
        _fail(
            "No API key is configured.\n"
            f"Run `archetype ai setup` or set {config.api_key_env} "
            "in your environment."
        )


def _scope(project_path: Path) -> str:
    package = detect_project_structure(project_path).get("top_level_package")
    return str(package) if package else ""


@click.group("ai", no_args_is_help=True)
def ai() -> None:
    """Optional AI-assisted architecture review and rule authoring.

    AI is opt-in and disabled by default. Run `archetype ai setup` to choose a
    provider, model, and API key. Archetype never sends code anywhere unless
    you explicitly run one of these commands.
    """


@ai.command("setup")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option("--show", is_flag=True, default=False, help="Show the resolved configuration.")
@click.option("--reset", is_flag=True, default=False, help="Disable AI and remove the stored key.")
@click.option("--base-url", default=None, help="OpenAI-compatible API base URL.")
@click.option("--model", default=None, help="Model name, e.g. gpt-4o-mini or llama3.1.")
@click.option("--api-key", default=None, help="API key to store (prefer the interactive prompt).")
@click.option("--api-key-env", default=None, help="Environment variable that holds the key.")
@click.option("--strict/--no-strict", default=None, help="Fail runs when AI findings reach the threshold.")
@click.option(
    "--fail-on",
    type=click.Choice(VALID_FAIL_ON),
    default=None,
    help="Severity threshold for strict mode.",
)
@click.option("--non-interactive", is_flag=True, default=False, help="Do not prompt; use flags/env.")
@click.option("--verify", is_flag=True, default=False, help="Make a small request to verify the key.")
def setup(
    path: Path,
    show: bool,
    reset: bool,
    base_url: str | None,
    model: str | None,
    api_key: str | None,
    api_key_env: str | None,
    strict: bool | None,
    fail_on: str | None,
    non_interactive: bool,
    verify: bool,
) -> None:
    """Configure AI settings in a user-level file (never inside the repository)."""
    project_path = path.resolve()
    current = _load_config(project_path)

    if show:
        click.echo("Archetype AI configuration")
        click.echo("==========================")
        click.echo(f"Config file: {current.config_path or user_config_path()}")
        click.echo(f"Enabled: {current.enabled}")
        click.echo(f"Provider: {current.provider}")
        click.echo(f"Base URL: {current.base_url}")
        click.echo(f"Model: {current.model}")
        click.echo(f"API key source: {current.api_key_source}")
        click.echo(f"API key: {mask_api_key(current.api_key)}")
        click.echo(f"Timeout: {current.timeout_seconds:g}s")
        click.echo(f"Strict: {current.strict} (fail on: {current.fail_on})")
        click.echo(f"Max files: {current.max_files}")
        click.echo(f"Max snippet chars: {current.max_snippet_chars}")
        raise SystemExit(0)

    if reset:
        reset_config = replace(current, enabled=False, api_key=None)
        target = save_user_ai_config(reset_config, api_key=None)
        click.echo(f"Disabled AI and cleared the stored key in {target}.")
        raise SystemExit(0)

    interactive = not non_interactive
    selected_base_url = base_url
    selected_model = model
    selected_key_env = api_key_env
    selected_strict = strict
    selected_fail_on = fail_on
    typed_key = api_key or ""

    if interactive:
        click.echo(
            "This writes a user-level config file, never your repository:\n"
            f"  {user_config_path()}\n"
            "You can also supply the key through an environment variable."
        )
        selected_base_url = click.prompt(
            "Base URL",
            default=base_url or current.base_url,
        )
        selected_model = click.prompt("Model", default=model or current.model)
        selected_key_env = click.prompt(
            "API key environment variable",
            default=api_key_env or current.api_key_env,
        )
        typed_key = click.prompt(
            "API key (leave blank to keep the existing key or use the environment)",
            default="",
            hide_input=True,
            show_default=False,
        )
        selected_strict = click.confirm(
            "Should AI findings fail the run in strict mode?",
            default=current.strict if strict is None else strict,
        )
        if selected_strict:
            selected_fail_on = click.prompt(
                "Fail on severity",
                type=click.Choice(VALID_FAIL_ON),
                default=fail_on or current.fail_on,
            )

    updated = with_overrides(
        current,
        enabled=True,
        base_url=selected_base_url,
        model=selected_model,
        api_key_env=selected_key_env,
        strict=selected_strict,
        fail_on=selected_fail_on,
    )

    if typed_key.strip():
        stored_key: str | None = typed_key.strip()
    elif current.api_key_source == "user config":
        stored_key = current.api_key
    else:
        stored_key = None

    save_config = replace(updated, api_key=None)
    target = save_user_ai_config(save_config, api_key=stored_key)
    click.echo(f"Saved AI configuration to {target}.")
    if stored_key is None and not os.environ.get(updated.api_key_env):
        click.echo(
            f"Note: no key was stored. Set {updated.api_key_env} before running "
            "AI commands."
        )
    click.echo("Next: archetype ai review .")
    click.echo("Or:   archetype ai interview .")

    if verify:
        verified = _load_config(project_path)
        _require_ready(verified)
        try:
            reply = LLMClient(verified).complete(
                [
                    {"role": "system", "content": "Reply with the single word OK."},
                    {"role": "user", "content": "ping"},
                ],
                max_tokens=8,
                temperature=0.0,
            )
        except AIError as exc:
            _fail(f"Verification failed: {exc}", 2)
        click.echo(f"Verified model {verified.model}: {reply.strip()[:80]}")
    raise SystemExit(0)


@ai.command("review")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option("--file", "files", multiple=True, help="Review a specific file (repeatable).")
@click.option("--changed-from", default=None, help="Review files changed from a git ref.")
@click.option("--max-files", type=click.IntRange(1), default=None, help="Maximum files to review.")
@click.option("--max-chars", type=click.IntRange(500), default=None, help="Code size budget.")
@click.option("--question", "questions", multiple=True, help="Add a custom hard question (repeatable).")
@click.option("--json", "as_json", is_flag=True, default=False, help="Emit structured JSON.")
@click.option("--strict/--no-strict", default=None, help="Fail the run on findings at the threshold.")
@click.option(
    "--fail-on",
    type=click.Choice(VALID_FAIL_ON),
    default=None,
    help="Severity threshold for strict mode.",
)
@click.option("--model", default=None, help="Override the configured model.")
@click.option("--no-graph", is_flag=True, default=False, help="Do not send import-graph facts.")
def review(
    path: Path,
    files: tuple[str, ...],
    changed_from: str | None,
    max_files: int | None,
    max_chars: int | None,
    questions: tuple[str, ...],
    as_json: bool,
    strict: bool | None,
    fail_on: str | None,
    model: str | None,
    no_graph: bool,
) -> None:
    """Ask the configured model to review code against the declared standards."""
    project_path = path.resolve()
    config = _load_config(project_path, overrides={"model": model})
    _require_ready(config)

    try:
        excludes = list(load_check_config(project_path).exclude_patterns or [])
    except ValueError as exc:
        _fail(str(exc))
    try:
        context = build_review_context(
            project_path,
            files=list(files) or None,
            changed_from=changed_from,
            excludes=excludes,
            max_files=max_files or config.max_files,
            max_snippet_chars=max_chars or config.max_snippet_chars,
            include_graph=not no_graph,
        )
    except ValueError as exc:
        _fail(str(exc))

    if not context.targets:
        _fail(
            "No Python files were selected for review. Pass --file, "
            "--changed-from, or check the project path."
        )

    try:
        report = run_review(config, context, extra_questions=questions)
    except AIRequestError as exc:
        _fail(f"AI request failed: {exc}", 2)
    except AIResponseError as exc:
        _fail(f"AI response could not be parsed: {exc}", 2)
    except AIConfigError as exc:
        _fail(str(exc))

    if as_json:
        payload = {
            "model": config.model,
            "reviewed": list(context.targets),
            "truncated": context.truncated,
            "discovered": context.discovered,
            **report.to_dict(),
        }
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        click.echo(format_review_text(report, context))

    effective_strict = config.strict if strict is None else strict
    effective_fail_on = fail_on or config.fail_on
    if effective_strict and should_fail(report, effective_fail_on):
        raise SystemExit(1)
    raise SystemExit(0)


@ai.command("interview")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option("--answers", "answers_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Read answers from a TOML file.")
@click.option("--template", is_flag=True, default=False, help="Print a fillable answers template.")
@click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Output path (default: architecture.py).")
@click.option("--append", is_flag=True, default=False, help="Append rules to an existing file.")
@click.option("--force", is_flag=True, default=False, help="Overwrite an existing output file.")
@click.option("--dry-run", is_flag=True, default=False, help="Print the generated source without writing.")
@click.option("--ai-draft", default=None, help="Draft one extra rule from plain-English policy.")
@click.option("--validate/--no-validate", "validate", default=True, help="Execute rules against the current graph.")
@click.option("--model", default=None, help="Override the configured model for --ai-draft.")
def interview(
    path: Path,
    answers_path: Path | None,
    template: bool,
    output: Path | None,
    append: bool,
    force: bool,
    dry_run: bool,
    ai_draft: str | None,
    validate: bool,
    model: str | None,
) -> None:
    """Answer senior questions and generate ready-to-run architecture rules."""
    if template:
        click.echo(render_answers_template(), nl=False)
        raise SystemExit(0)

    project_path = path.resolve()
    scope = _scope(project_path)

    if answers_path is not None:
        try:
            answers = load_answers(answers_path)
        except ValueError as exc:
            _fail(str(exc))
    else:
        click.echo(
            "Answer the architecture questions below. Press Enter to accept the default.\n"
            f"Detected package: {scope or '(none)'}"
        )
        answers = interactive_answers()

    policy = ai_draft or str(answers.get("extra_policy") or "")
    try:
        generated = generate_rules(answers, scope=scope)
    except ValueError as exc:
        _fail(str(exc))

    extra_code: str | None = None
    if policy.strip():
        config = _load_config(project_path, overrides={"model": model})
        _require_ready(config)
        try:
            extra_code, _ = draft_rule_with_ai(
                policy,
                config=config,
                standards=load_standards(project_path),
                scope=scope,
                project_root=project_path,
            )
        except (AIError, ValueError) as exc:
            _fail(f"Could not draft the extra rule: {exc}", 2)

    if not generated.blocks and extra_code is None:
        _fail("No rules were selected. Re-run and answer at least one question.")

    full_source = render_architecture(generated, scope=scope)
    fragment_source = render_fragment(generated)
    if extra_code is not None:
        drafted_block = "\n".join(
            [
                "",
                f"# Drafted from policy: {policy.strip()}",
                _FULL_DRAFT_IMPORTS,
                "",
                extra_code,
            ]
        )
        full_source = full_source.rstrip() + "\n" + drafted_block + "\n"
        fragment_source = fragment_source.rstrip() + "\n" + drafted_block + "\n"

    target = output if output is not None else project_path / "architecture.py"
    if not target.is_absolute():
        target = project_path / target
    target = target.resolve()

    existing_text = target.read_text(encoding="utf-8") if target.is_file() else None
    if existing_text is not None and not append and not force and not dry_run:
        if not answers_path and sys.stdin.isatty():
            if not click.confirm(f"{target} exists. Overwrite?", default=False):
                click.echo("Existing file kept unchanged.")
                raise SystemExit(0)
        else:
            _fail(
                f"{target} already exists. Use --append to add the new rules, "
                "or --force to overwrite."
            )

    if append and existing_text is not None:
        content = existing_text.rstrip() + "\n\n" + fragment_source
    elif existing_text is not None and not force and not dry_run:
        content = full_source
    else:
        content = full_source

    if dry_run:
        click.echo(content, nl=False)
        raise SystemExit(0)

    if validate:
        try:
            results = validate_generated_source(project_path, content)
        except ValueError as exc:
            _fail(str(exc))
        errors = [result for result in results if result.error is not None]
        click.echo("Validation against the current import graph:")
        for line in summarize_validation(results):
            click.echo(line)
        if errors:
            _fail(
                "Refusing to write rules that raise errors. Fix the answers or "
                "use --dry-run to inspect the generated source."
            )

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        _fail(f"Unable to write {target}: {exc}")

    action = "Updated" if append and existing_text is not None else "Wrote"
    click.echo(f"{action} {target} with {len(generated.blocks)} rule(s).")
    if extra_code is not None:
        click.echo("Included 1 AI-drafted rule.")
    click.echo(f"Run: archetype check {project_path}")
    raise SystemExit(0)

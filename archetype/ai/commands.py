"""Click commands for Archetype's optional AI-assisted features."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import click

from archetype.ai.client import LLMClient
from archetype.ai.config import (
    load_ai_config,
    mask_api_key,
    save_user_ai_config,
    user_config_path,
    validate_base_url,
    with_overrides,
)
from archetype.ai.errors import AIConfigError, AIError
from archetype.ai.interview import (
    VALIDATION_ERROR,
    draft_rule_with_ai,
    generate_rules,
    interactive_answers,
    is_flagged,
    load_answers,
    overall_validation_status,
    render_answers_template,
    render_architecture,
    render_fragment,
    rule_names,
    summarize_validation,
    validate_generated_source,
    validate_new_rules,
)
from archetype.ai.standards import load_standards
from archetype.init import detect_project_structure

_FULL_DRAFT_IMPORTS = "\n".join(
    [
        "from archetype import group, imports, rule",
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


def _require_httpx() -> None:
    try:
        import httpx  # noqa: F401
    except ImportError:
        raise click.ClickException(
            "AI commands require the optional 'ai' extra. "
            'Install it with: pip install "archetype-py[ai]"'
        ) from None


def _load_config(
    *,
    overrides: dict[str, object] | None = None,
    include_environment: bool = True,
):
    try:
        return load_ai_config(
            overrides=overrides, include_environment=include_environment
        )
    except AIConfigError as exc:
        _fail(str(exc))


def _require_ready(config) -> None:
    if not config.enabled:
        _fail(
            "AI features are disabled.\n"
            "Enable them with `archetype ai setup`."
        )
    if not config.base_url or not config.model:
        _fail(
            "AI is not fully configured.\n"
            "Run `archetype ai setup` to choose a base URL and model."
        )
    if not config.api_key:
        _fail(
            "No API key was found.\n"
            f"Run `archetype ai setup` or set {config.api_key_env} "
            "in your environment."
        )


def _scope(project_path: Path) -> str:
    package = detect_project_structure(project_path).get("top_level_package")
    return str(package) if package else ""


@click.group("ai", no_args_is_help=True)
def ai() -> None:
    """Optional AI-assisted architecture rule authoring.

    AI is opt-in and disabled by default. Run `archetype ai setup` to choose an
    endpoint, a model, and the environment variable that holds your key.
    Archetype never sends code anywhere unless you explicitly run one of these
    commands.
    """


@ai.command("setup")
@click.argument(
    "path",
    required=False,
    default=".",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option("--show", is_flag=True, default=False, help="Show the resolved configuration.")
@click.option("--reset", is_flag=True, default=False, help="Disable AI.")
@click.option("--base-url", default=None, help="OpenAI-compatible API base URL.")
@click.option("--model", default=None, help="Model name to use for completions.")
@click.option("--api-key-env", default=None, help="Environment variable that holds the key.")
@click.option("--non-interactive", is_flag=True, default=False, help="Do not prompt; use flags only.")
@click.option("--verify", is_flag=True, default=False, help="Make a small request to verify the configuration.")
def setup(
    path: Path,
    show: bool,
    reset: bool,
    base_url: str | None,
    model: str | None,
    api_key_env: str | None,
    non_interactive: bool,
    verify: bool,
) -> None:
    """Configure AI settings in a user-level file (never inside the repository)."""
    _require_httpx()
    del path  # settings live in a user-level file; the repository is never read

    if show:
        current = _load_config()
        click.echo("Archetype AI configuration")
        click.echo("==========================")
        click.echo(f"Config file: {current.config_path or user_config_path()}")
        click.echo(f"Enabled: {current.enabled}")
        click.echo(f"Base URL: {current.base_url or '(not set)'}")
        click.echo(f"Model: {current.model or '(not set)'}")
        click.echo(f"API key source: {current.api_key_source}")
        click.echo(f"API key: {mask_api_key(current.api_key)}")
        click.echo(f"Timeout: {current.timeout_seconds:g}s")
        raise SystemExit(0)

    current = _load_config(include_environment=False)

    if reset:
        target = save_user_ai_config(replace(current, enabled=False))
        click.echo(f"Disabled AI in {target}.")
        raise SystemExit(0)

    interactive = not non_interactive
    selected_base_url = base_url or current.base_url
    selected_model = model or current.model
    selected_key_env = api_key_env or current.api_key_env

    if interactive:
        click.echo(
            "This writes a user-level config file, never your repository:\n"
            f"  {user_config_path()}\n"
            "The API key itself is read from an environment variable and is "
            "never stored."
        )
        selected_base_url = click.prompt(
            "Base URL",
            default=selected_base_url or "",
            show_default=bool(selected_base_url),
        )
        selected_model = click.prompt(
            "Model",
            default=selected_model or "",
            show_default=bool(selected_model),
        )
        selected_key_env = click.prompt(
            "API key environment variable",
            default=selected_key_env,
        )

    if not selected_base_url or not selected_base_url.strip():
        _fail(
            "A base URL is required. Run `archetype ai setup --base-url ... "
            "--model ...`."
        )
    if not selected_model or not selected_model.strip():
        _fail(
            "A model is required. Run `archetype ai setup --base-url ... "
            "--model ...`."
        )
    try:
        validate_base_url(selected_base_url.strip())
    except AIConfigError as exc:
        _fail(str(exc))

    updated = with_overrides(
        current,
        enabled=True,
        base_url=selected_base_url.strip(),
        model=selected_model.strip(),
        api_key_env=selected_key_env.strip(),
    )

    target = save_user_ai_config(updated)
    click.echo(f"Saved AI configuration to {target}.")
    click.echo("Set the API key in your environment before running AI commands:")
    click.echo(f"  bash:       export {updated.api_key_env}='...'")
    click.echo(f"  PowerShell: $env:{updated.api_key_env}='...'")
    click.echo("Next: archetype ai interview .")

    if verify:
        verified = _load_config()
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
@click.option("--dry-run", is_flag=True, default=False, help="Print the generated source without writing; validation still runs.")
@click.option("--ai-draft", default=None, help="Draft one extra rule from plain-English policy.")
@click.option("--allow-flagged", is_flag=True, default=False, help="Write rules even when validation is flagged (MISSING patterns or existing violations).")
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
    allow_flagged: bool,
    model: str | None,
) -> None:
    """Answer senior questions and generate ready-to-run architecture rules."""
    _require_httpx()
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

    target = output if output is not None else project_path / "architecture.py"
    if not target.is_absolute():
        target = project_path / target
    target = target.resolve()
    existing_text = target.read_text(encoding="utf-8") if target.is_file() else None
    existing_names = (
        rule_names(existing_text) if append and existing_text is not None else set()
    )

    policy = ai_draft or str(answers.get("extra_policy") or "")
    try:
        generated = generate_rules(
            answers,
            scope=scope,
            reserved_names=existing_names,
        )
    except ValueError as exc:
        _fail(str(exc))

    extra_code: str | None = None
    if policy.strip():
        config = _load_config(overrides={"model": model})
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
    else:
        content = full_source

    try:
        if append and existing_text is not None:
            # The merged file has to load, but only the new rules decide
            # whether it is written: violations in rules that were already
            # there are not this command's to block on.
            new_names = {block.name for block in generated.blocks}
            if extra_code is not None:
                new_names |= rule_names(extra_code)
            results = validate_new_rules(project_path, content, new_names)
        else:
            results = validate_generated_source(project_path, content)
    except ValueError as exc:
        _fail(str(exc))

    status = overall_validation_status(results)
    report = summarize_validation(results)

    if dry_run:
        click.echo("# Validation against the current import graph:")
        for line in report:
            click.echo(f"# {line}")
        click.echo(content, nl=False)
        raise SystemExit(1 if status == VALIDATION_ERROR else 0)

    click.echo("Validation against the current import graph:")
    for line in report:
        click.echo(line)

    if status == VALIDATION_ERROR:
        _fail(
            "Refusing to write rules that raise errors. Fix the answers or "
            "use --dry-run to inspect the generated source."
        )

    if is_flagged(results) and not allow_flagged:
        if answers_path is not None or not sys.stdin.isatty():
            _fail(
                "Validation flagged the generated rules (MISSING patterns or "
                "existing violations). Re-run with --allow-flagged to write "
                "them anyway."
            )
        if not click.confirm("Write flagged rules anyway?", default=False):
            click.echo(
                "Existing file kept unchanged."
                if existing_text is not None
                else "No file written."
            )
            raise SystemExit(0)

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

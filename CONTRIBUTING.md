# Contributing

## Welcome
Contributions are welcome.
Bug reports, feature requests, documentation improvements, and code contributions of all sizes are appreciated.

First open-source contribution? Issues labeled
[`good first issue`](https://github.com/MossabArektout/archetype-py/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
are small and self-contained. Comment on one to claim it and ask any question there, however basic.

## Before you start
For anything beyond a small typo fix, please open an issue before writing code.
This keeps work aligned with the project direction and helps us agree on scope early.
It also avoids wasted effort if a proposal is out of scope or already planned differently.

## Development setup
```bash
# 1) Fork the repo on GitHub (requires GitHub CLI)
gh repo fork MossabArektout/archetype-py --clone=true

# 2) Enter the project directory
cd archetype-py

# 3) Create and activate a virtual environment
python3 -m venv .venv        # Windows: python -m venv .venv
source .venv/bin/activate    # Windows (PowerShell): .venv\Scripts\Activate.ps1
source .venv/bin/activate
# On Windows (PowerShell):
python -m venv .venv
.venv\Scripts\Activate.ps1

# 4) Install in development mode with dev dependencies
python -m pip install --upgrade pip
pip install -e ".[dev]"

# 5) Run tests to verify setup
pytest
```

## Project structure
- `archetype/` contains the main package code, including analysis, DSL, built-in rules, CLI, reporter, and pytest plugin.
- `archetype/templates/` holds the curated rule sets that `archetype add` installs. [Rule templates](https://archetype-py.com/templates/#adding-a-template) explains how to add one.
- `tests/` contains the full automated test suite and test fixtures.
- `architecture.py` defines Archetype’s own architecture rules and is used for self-enforcement.
- `pyproject.toml` contains package metadata, dependencies, entry points, and build configuration.
- `constraints-minimum.txt` pins the oldest supported runtime dependency versions; CI installs them to prove the floors in `pyproject.toml` are real.
- `scripts/generate_pypi_md.py` regenerates `PYPI.md` (the PyPI long description) from `README.md`; run it after changing `README.md`, or the CI sync check fails.
- `.github/workflows/` contains CI and release automation workflows.
- `README.md` is the user-facing overview and quickstart; `docs/` holds the full reference (rules, CLI, integrations, report formats).
- `website/` holds the code of the documentation site: `mkdocs.yml`, the theme (template, styles, scripts, fonts, logo), the build hook, and `requirements.txt`. The pages themselves stay in `docs/`. Preview it with `python -m pip install -r website/requirements.txt`, then `python -m mkdocs serve -f website/mkdocs.yml`.
- `CHANGELOG.md` tracks release history and major changes.

## Making changes
```bash
# 1) Create a branch with a descriptive name
git checkout -b fix/import-graph-relative-resolution

# 2) Make your changes and update/add tests
# (edit files)

# 3) Run the full test suite
pytest

# 4) Run mypy on the public API (mypy is in the dev extra installed above)
mypy --strict archetype/api.py archetype/project.py

# 5) Run Archetype checks against this codebase
archetype check .

# 6) Commit and push your branch
git add -A
git commit -m "Fix relative import resolution in graph builder"
git push -u origin fix/import-graph-relative-resolution
```
Open a pull request from your branch to `main`.

## Pull request guidelines
- The PR description explains what changed and why.
- All tests pass.
- `mypy --strict archetype/api.py archetype/project.py` passes.
- `archetype check .` passes.
- New features include tests.
- Commit messages are clear and descriptive.

## AI-assisted contributions
AI-assisted contributions are welcome. If you use them:
- Say so in the PR description (for example, "Written with help from an AI assistant").
- Make sure you understand every change you submit and can explain it in review.
- Make sure all tests and `archetype check .` pass before opening the PR.

<details>
<summary>Pull request template preview</summary>

```md
## Summary
- What changed?
- Why was this change needed?

## Changes
- 
- 

## How to test
- [ ] Ran full test suite: `pytest`
- [ ] Ran type checks: `mypy --strict archetype/api.py archetype/project.py`
- [ ] Ran architecture checks: `archetype check .`

## Related issue
Closes #

## Checklist
- [ ] PR description explains what changed and why
- [ ] All tests pass
- [ ] `mypy --strict archetype/api.py archetype/project.py` passes
- [ ] `archetype check .` passes
- [ ] New features include tests
- [ ] Commit messages are clear and descriptive
```

</details>

## Reporting bugs
Open a GitHub issue with a minimal reproducible example.
Include your Python version and operating system.

## Suggesting features
Open a GitHub issue that explains the use case and the problem it solves.
Describe the problem first, not only the proposed solution, so we can discuss the best approach.

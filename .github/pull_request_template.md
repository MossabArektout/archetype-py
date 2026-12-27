<!--
Thanks for contributing! For anything beyond a small fix, please open an issue
first so we can agree on the approach. See CONTRIBUTING.md for the setup.
-->

## Summary

<!-- What does this change, and why? For a bug, what was the cause? -->

Closes #

## How was it tested?

<!-- The tests you added, and anything you tried by hand. Before and after output helps. -->

## Notes for reviewers

<!-- Breaking changes, trade-offs, or parts you're unsure about. Delete this section if there are none. -->

## Checklist

<!-- Not everything applies to every change: write "n/a" next to what doesn't. -->

- [ ] Tests cover the change (a bug fix has a test that fails without it)
- [ ] `pytest` passes
- [ ] `ruff check archetype tests` passes
- [ ] `mypy --strict archetype/api.py archetype/project.py` passes
- [ ] `archetype check .` passes
- [ ] `docs/` and the "Unreleased" section of `CHANGELOG.md` are updated, if users will notice the change
- [ ] `python scripts/generate_pypi_md.py` was run, if `README.md` changed
- [ ] If I used an AI assistant, I say so above, and I understand and can explain every line

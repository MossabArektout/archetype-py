---
seo_title: 'Install archetype-py | Architecture Testing for Python'
description: >-
  Install archetype-py from PyPI with pip, uv or Poetry. Needs Python 3.11 or newer, and checks your code without importing or running it.
---

# Installation

Archetype needs Python 3.11 or newer. It's published on PyPI as `archetype-py`, and installs a command called `archetype`.

Install it as a development dependency of the project you want to check:

=== "pip"

    ```bash
    pip install archetype-py
    ```

=== "uv"

    ```bash
    uv add --dev archetype-py
    ```

=== "Poetry"

    ```bash
    poetry add --group dev archetype-py
    ```

=== "PDM"

    ```bash
    pdm add -dG dev archetype-py
    ```

Check that it works:

```console
$ archetype --version
archetype, version 0.8.0
```


If the `archetype` command is unavailable in your environment, run the same CLI
through the Python interpreter where Archetype is installed:

```bash
python -m archetype check .
```

## Why install it in the project

Archetype only reads your source files; it never imports them. So it doesn't need your project's dependencies to be installed. Installing it in the project's environment still has two advantages:

- **pytest picks it up.** With Archetype installed, `pytest` collects the rules in `architecture.py` and runs each one as a test. See [pytest](integrations.md#pytest).
- **Everyone runs the same version.** Pin it with your other development tools so CI and every machine agree on the results.

If you only want the command line tool, you can also install it on its own with `pipx install archetype-py` or `uv tool install archetype-py`.

## What gets installed

- The `archetype` command. See the [CLI reference](usage.md).
- The `archetype` Python package, which you import in `architecture.py`. See [Writing rules](rules.md).
- A pytest plugin, registered automatically.

Archetype's own dependencies are small: `networkx`, `click` and `rich`. The optional extra `archetype-py[ai]` adds `httpx`, only needed for the `archetype ai` commands.

## Next steps

- [Quick start](quickstart.md): write your first rule and run it.
- [Tutorial](tutorial.md): build a full rule set step by step.

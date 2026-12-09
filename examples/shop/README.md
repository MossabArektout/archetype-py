# Shop example

The small online shop from the [tutorial](https://mossabarektout.github.io/archetype-py/tutorial/),
with the rules from its step 3 in [`architecture.py`](./architecture.py).

```text
shop/
    api/            HTTP routes; call services
    services/       business logic; call repositories and core
    repositories/   data access; call db
    db/             storage
    core/           shared helpers
architecture.py     the rules
```

## Run it

```bash
pip install archetype-py
cd examples/shop
archetype check .
```

All three rules pass. To see a violation, add `from shop.db import session`
to the top of `shop/api/routes.py` and run the check again.

`pytest` also runs the rules once archetype is installed. Run it from a copy of
this folder outside the archetype repository: the repository's own pytest
settings turn the archetype plugin off.

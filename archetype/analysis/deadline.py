"""Cooperative deadlines for rules declared with ``@rule(timeout=...)``.

A Python thread cannot be stopped from outside. When a rule with a timeout
runs too long, the runner reports it as timed out and moves on, but the
thread running it keeps going. To make that thread stop, the long graph
traversals in the DSL and built-in rules call :func:`check_deadline`, which
raises :class:`RuleTimeout` once the rule's deadline has passed.

The deadline lives in a :class:`contextvars.ContextVar`, so each rule thread
sees only its own deadline and rules without a timeout never see one.
Arbitrary user code inside a rule (a ``time.sleep`` or a custom loop) does
not call :func:`check_deadline` and cannot be interrupted.
"""

from __future__ import annotations

import contextvars
import time

_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "archetype_rule_deadline", default=None
)


class RuleTimeout(BaseException):
    """Raised inside a rule thread once its deadline has passed.

    It derives from ``BaseException`` so that a rule's own
    ``except Exception:`` cannot swallow it and keep the thread running.
    """


def set_deadline(seconds: float) -> None:
    """Set the deadline for the current context to ``seconds`` from now."""
    _deadline.set(time.monotonic() + seconds)


def check_deadline() -> None:
    """Raise :class:`RuleTimeout` if the current rule's deadline has passed."""
    deadline = _deadline.get()
    if deadline is not None and time.monotonic() >= deadline:
        raise RuleTimeout()

"""Client for the card payment provider.

Only ``payments.services`` may import this module: the rest of the project
charges cards through ``payments.services.charge()`` and never sees the
provider. Swapping providers then touches this file alone.

This sandbox client approves every card token except ``tok_declined``, so the
example runs offline. Replace ``charge()`` with your provider's SDK call.
"""

import hashlib
from dataclasses import dataclass

from boxoffice.common.money import Money

DECLINED_TEST_TOKEN = "tok_declined"


@dataclass(frozen=True, slots=True)
class ChargeResult:
    approved: bool
    provider_reference: str = ""
    decline_reason: str = ""


def charge(*, amount: Money, card_token: str, idempotency_key: str) -> ChargeResult:
    if card_token == DECLINED_TEST_TOKEN:
        return ChargeResult(approved=False, decline_reason="card declined")
    digest = hashlib.sha256(f"{idempotency_key}:{amount}".encode()).hexdigest()
    return ChargeResult(approved=True, provider_reference=f"ch_{digest[:24]}")

"""What other apps may ask of payments."""

from boxoffice.common.money import Money

from . import gateway, repositories
from .domain import Payment, PaymentDeclined, PaymentStatus


def charge(*, reference: str, amount: Money, card_token: str) -> Payment:
    """Charge a card, record the attempt, and raise ``PaymentDeclined`` if it fails."""
    result = gateway.charge(amount=amount, card_token=card_token, idempotency_key=reference)
    payment = Payment(
        reference=reference,
        amount=amount,
        status=PaymentStatus.SUCCEEDED if result.approved else PaymentStatus.DECLINED,
        provider_reference=result.provider_reference,
    )
    repositories.record(payment)
    if not result.approved:
        raise PaymentDeclined(f"Payment was declined: {result.decline_reason}.")
    return payment

"""The only module in this app that queries the database."""

from . import models
from .domain import Payment


def record(payment: Payment) -> None:
    models.Payment.objects.update_or_create(
        reference=payment.reference,
        defaults={
            "amount": payment.amount.amount,
            "currency": payment.amount.currency,
            "status": payment.status.value,
            "provider_reference": payment.provider_reference,
        },
    )

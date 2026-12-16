"""Use cases for buying tickets.

This is where apps meet: orders calls the services of accounts, events and
payments, never their models or repositories.
"""

from datetime import datetime

from django.db import transaction

from boxoffice.accounts import services as accounts
from boxoffice.events import services as events
from boxoffice.payments import services as payments
from boxoffice.payments.domain import PaymentDeclined

from . import repositories
from .domain import Order, OrderNotFound


def place_order(
    *,
    customer_id: int,
    event_id: int,
    quantity: int,
    card_token: str,
    now: datetime | None = None,
) -> Order:
    """Reserve seats, charge the card, and return the paid order.

    The card is charged outside the database transaction, so a slow payment
    provider never holds row locks. If the charge is declined, the seats go
    back on sale and the order is cancelled before ``PaymentDeclined`` is
    raised.
    """
    Order.check_quantity(quantity)
    accounts.get_customer(customer_id).ensure_can_purchase()

    with transaction.atomic():
        event = events.reserve_seats(event_id, quantity, now=now)
        order = repositories.add(
            Order.place(
                customer_id=customer_id,
                event_id=event_id,
                quantity=quantity,
                unit_price=event.ticket_price,
            )
        )

    try:
        payments.charge(reference=order.reference, amount=order.total, card_token=card_token)
    except PaymentDeclined:
        with transaction.atomic():
            events.release_seats(event_id, quantity)
            repositories.save_status(order.cancel())
        raise

    return repositories.save_status(order.mark_paid())


def get_order(order_id: int, *, customer_id: int) -> Order:
    """Return one of the customer's own orders."""
    order = repositories.get(order_id)
    if order.customer_id != customer_id:
        raise OrderNotFound(f"Order {order_id} does not exist.")
    return order

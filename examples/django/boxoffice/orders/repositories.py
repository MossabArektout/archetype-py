"""The only module in this app that queries the database."""

from boxoffice.common.money import Money

from . import models
from .domain import Order, OrderNotFound, OrderStatus


def add(order: Order) -> Order:
    row = models.Order.objects.create(
        customer_id=order.customer_id,
        event_id=order.event_id,
        quantity=order.quantity,
        unit_price_amount=order.unit_price.amount,
        unit_price_currency=order.unit_price.currency,
        status=order.status.value,
    )
    return _to_domain(row)


def get(order_id: int) -> Order:
    row = models.Order.objects.filter(pk=order_id).first()
    if row is None:
        raise OrderNotFound(f"Order {order_id} does not exist.")
    return _to_domain(row)


def save_status(order: Order) -> Order:
    models.Order.objects.filter(pk=order.id).update(status=order.status.value)
    return order


def _to_domain(row: models.Order) -> Order:
    return Order(
        id=row.pk,
        customer_id=row.customer_id,
        event_id=row.event_id,
        quantity=row.quantity,
        unit_price=Money(row.unit_price_amount, row.unit_price_currency),
        status=OrderStatus(row.status),
    )

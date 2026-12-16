"""Business rules, tested without Django: the payoff of keeping the domain pure.

Run alone with ``python -m unittest tests.test_domain``; no settings or database needed.
"""

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from boxoffice.accounts.domain import Customer, CustomerNotVerified
from boxoffice.common.money import Money
from boxoffice.events.domain import Event, NotEnoughSeats, SalesClosed
from boxoffice.orders.domain import InvalidOrder, Order, OrderStatus

NOW = datetime(2027, 3, 1, 12, 0, tzinfo=UTC)


def make_event(**changes: object) -> Event:
    fields: dict[str, object] = {
        "id": 1,
        "title": "Jazz night",
        "venue": "Blue Room",
        "starts_at": NOW + timedelta(days=7),
        "capacity": 100,
        "tickets_sold": 98,
        "ticket_price": Money(Decimal("25.00"), "EUR"),
    }
    fields.update(changes)
    return Event(**fields)  # type: ignore[arg-type]


class MoneyTests(unittest.TestCase):
    def test_rounds_to_cents_and_adds_in_one_currency(self) -> None:
        total = Money(Decimal("10.005"), "EUR") + Money(Decimal("0.10"), "EUR")
        self.assertEqual(total, Money(Decimal("10.10"), "EUR"))

    def test_refuses_floats_and_mixed_currencies(self) -> None:
        with self.assertRaises(TypeError):
            Money(10.5, "EUR")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Money(Decimal("1.00"), "EUR") + Money(Decimal("1.00"), "USD")


class EventTests(unittest.TestCase):
    def test_reserve_sells_seats(self) -> None:
        event = make_event().reserve(2, now=NOW)
        self.assertEqual(event.seats_left, 0)

    def test_reserve_refuses_more_seats_than_left(self) -> None:
        with self.assertRaises(NotEnoughSeats):
            make_event().reserve(3, now=NOW)

    def test_reserve_refuses_once_the_event_started(self) -> None:
        with self.assertRaises(SalesClosed):
            make_event().reserve(1, now=NOW + timedelta(days=8))

    def test_release_puts_seats_back_on_sale(self) -> None:
        self.assertEqual(make_event().release(8).seats_left, 10)


class OrderTests(unittest.TestCase):
    def place(self, quantity: int = 2) -> Order:
        return Order.place(
            customer_id=1, event_id=1, quantity=quantity, unit_price=Money(Decimal("25.00"), "EUR")
        )

    def test_total_is_unit_price_times_quantity(self) -> None:
        self.assertEqual(self.place(3).total, Money(Decimal("75.00"), "EUR"))

    def test_quantity_is_limited(self) -> None:
        for quantity in (0, 11):
            with self.subTest(quantity=quantity), self.assertRaises(InvalidOrder):
                self.place(quantity)

    def test_a_pending_order_is_paid_or_cancelled_once(self) -> None:
        paid = self.place().mark_paid()
        self.assertIs(paid.status, OrderStatus.PAID)
        with self.assertRaises(InvalidOrder):
            paid.cancel()
        with self.assertRaises(InvalidOrder):
            self.place().cancel().mark_paid()

    def test_unsaved_order_has_no_reference(self) -> None:
        with self.assertRaises(ValueError):
            _ = self.place().reference


class CustomerTests(unittest.TestCase):
    def test_unverified_customers_cannot_buy(self) -> None:
        with self.assertRaises(CustomerNotVerified):
            Customer(id=1, email="a@example.com", is_verified=False).ensure_can_purchase()

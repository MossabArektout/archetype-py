"""Buying tickets end to end: services, repositories, database and the JSON API."""

import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from boxoffice.accounts.models import Customer
from boxoffice.events.domain import NotEnoughSeats
from boxoffice.events.models import Event
from boxoffice.orders import services
from boxoffice.orders.domain import OrderStatus
from boxoffice.orders.models import Order
from boxoffice.payments.domain import PaymentDeclined
from boxoffice.payments.models import Payment


class BoxOfficeTestCase(TestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        user = get_user_model().objects.create_user("ada", "ada@example.com", "pw")
        cls.user = user
        cls.customer = Customer.objects.create(user=user, is_verified=True)
        cls.event = Event.objects.create(
            title="Jazz night",
            venue="Blue Room",
            starts_at=timezone.now() + timedelta(days=7),
            capacity=5,
            price_amount=Decimal("25.00"),
        )

    def place(self, quantity: int = 2, card_token: str = "tok_visa"):
        return services.place_order(
            customer_id=self.customer.pk,
            event_id=self.event.pk,
            quantity=quantity,
            card_token=card_token,
        )


class PlaceOrderTests(BoxOfficeTestCase):
    def test_a_paid_order_sells_seats_and_records_the_payment(self) -> None:
        order = self.place()

        self.assertIs(order.status, OrderStatus.PAID)
        self.event.refresh_from_db()
        self.assertEqual(self.event.tickets_sold, 2)
        payment = Payment.objects.get(reference=order.reference)
        self.assertEqual(payment.amount, Decimal("50.00"))
        self.assertEqual(payment.status, "succeeded")

    def test_a_declined_card_cancels_the_order_and_releases_the_seats(self) -> None:
        with self.assertRaises(PaymentDeclined):
            self.place(card_token="tok_declined")

        self.event.refresh_from_db()
        self.assertEqual(self.event.tickets_sold, 0)
        self.assertEqual(Order.objects.get().status, OrderStatus.CANCELLED.value)

    def test_cannot_buy_more_seats_than_left(self) -> None:
        with self.assertRaises(NotEnoughSeats):
            self.place(quantity=6)
        self.assertFalse(Order.objects.exists())


class OrderApiTests(BoxOfficeTestCase):
    def post(self, payload: object):
        return self.client.post(
            reverse("orders:place"), json.dumps(payload), content_type="application/json"
        )

    def test_place_and_read_an_order(self) -> None:
        self.client.force_login(self.user)

        created = self.post({"event_id": self.event.pk, "quantity": 2, "card_token": "tok_visa"})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["total"], {"amount": "50.00", "currency": "EUR"})

        detail = self.client.get(reverse("orders:detail", args=[created.json()["id"]]))
        self.assertEqual(detail.json()["status"], "paid")

    def test_errors_map_to_status_codes(self) -> None:
        self.assertEqual(self.post({}).status_code, 401)
        self.client.force_login(self.user)
        self.assertEqual(self.post({"event_id": "x"}).status_code, 400)
        self.assertEqual(
            self.post({"event_id": 999, "quantity": 1, "card_token": "tok_visa"}).status_code, 404
        )
        declined = self.post(
            {"event_id": self.event.pk, "quantity": 1, "card_token": "tok_declined"}
        )
        self.assertEqual(declined.status_code, 402)
        sold_out = self.post({"event_id": self.event.pk, "quantity": 5, "card_token": "tok_visa"})
        self.assertEqual(sold_out.status_code, 201)
        self.assertEqual(
            self.post({"event_id": self.event.pk, "quantity": 1, "card_token": "x"}).status_code,
            409,
        )

    def test_customers_only_see_their_own_orders(self) -> None:
        order = self.place()
        other = get_user_model().objects.create_user("bob", "bob@example.com", "pw")
        Customer.objects.create(user=other, is_verified=True)
        self.client.force_login(other)

        response = self.client.get(reverse("orders:detail", args=[order.id]))

        self.assertEqual(response.status_code, 404)

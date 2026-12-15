from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from boxoffice.events.models import Event


class EventApiTests(TestCase):
    def test_lists_upcoming_events_only(self) -> None:
        now = timezone.now()
        for title, starts_at in (
            ("Past gig", now - timedelta(days=1)),
            ("Jazz night", now + timedelta(days=7)),
        ):
            Event.objects.create(
                title=title,
                venue="Blue Room",
                starts_at=starts_at,
                capacity=100,
                tickets_sold=40,
                price_amount=Decimal("25.00"),
            )

        response = self.client.get(reverse("events:list"))

        events = response.json()["events"]
        self.assertEqual([event["title"] for event in events], ["Jazz night"])
        self.assertEqual(events[0]["seats_left"], 60)
        self.assertEqual(events[0]["ticket_price"], {"amount": "25.00", "currency": "EUR"})

    def test_unknown_event_is_404(self) -> None:
        response = self.client.get(reverse("events:detail", args=[999]))

        self.assertEqual(response.status_code, 404)

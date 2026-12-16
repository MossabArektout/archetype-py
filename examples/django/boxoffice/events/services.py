"""What other apps and views may ask of events."""

from datetime import datetime

from django.db import transaction
from django.utils import timezone

from . import repositories
from .domain import Event


def upcoming_events(*, now: datetime | None = None) -> list[Event]:
    return repositories.upcoming(now or timezone.now())


def get_event(event_id: int) -> Event:
    return repositories.get(event_id)


def reserve_seats(event_id: int, quantity: int, *, now: datetime | None = None) -> Event:
    with transaction.atomic():
        event = repositories.get(event_id, for_update=True)
        event = event.reserve(quantity, now=now or timezone.now())
        repositories.save_tickets_sold(event)
    return event


def release_seats(event_id: int, quantity: int) -> Event:
    with transaction.atomic():
        event = repositories.get(event_id, for_update=True).release(quantity)
        repositories.save_tickets_sold(event)
    return event

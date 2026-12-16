"""The only module in this app that queries the database."""

from datetime import datetime

from boxoffice.common.money import Money

from . import models
from .domain import Event, EventNotFound


def get(event_id: int, *, for_update: bool = False) -> Event:
    rows = models.Event.objects.filter(pk=event_id)
    if for_update:
        rows = rows.select_for_update()
    row = rows.first()
    if row is None:
        raise EventNotFound(f"Event {event_id} does not exist.")
    return _to_domain(row)


def upcoming(now: datetime) -> list[Event]:
    return [_to_domain(row) for row in models.Event.objects.filter(starts_at__gt=now)]


def save_tickets_sold(event: Event) -> None:
    models.Event.objects.filter(pk=event.id).update(tickets_sold=event.tickets_sold)


def _to_domain(row: models.Event) -> Event:
    return Event(
        id=row.pk,
        title=row.title,
        venue=row.venue,
        starts_at=row.starts_at,
        capacity=row.capacity,
        tickets_sold=row.tickets_sold,
        ticket_price=Money(row.price_amount, row.price_currency),
    )

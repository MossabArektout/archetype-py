from .domain import Event


def event_to_dict(event: Event) -> dict[str, object]:
    return {
        "id": event.id,
        "title": event.title,
        "venue": event.venue,
        "starts_at": event.starts_at.isoformat(),
        "seats_left": event.seats_left,
        "ticket_price": {
            "amount": str(event.ticket_price.amount),
            "currency": event.ticket_price.currency,
        },
    }

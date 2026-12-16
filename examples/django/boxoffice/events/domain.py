from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from boxoffice.common.errors import DomainError, NotFound
from boxoffice.common.money import Money


class EventNotFound(NotFound):
    pass


class SalesClosed(DomainError):
    pass


class NotEnoughSeats(DomainError):
    pass


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    title: str
    venue: str
    starts_at: datetime
    capacity: int
    tickets_sold: int
    ticket_price: Money

    @property
    def seats_left(self) -> int:
        return self.capacity - self.tickets_sold

    def reserve(self, quantity: int, *, now: datetime) -> Event:
        """Return the event with ``quantity`` more seats sold."""
        if quantity < 1:
            raise ValueError("Reserve at least one seat.")
        if now >= self.starts_at:
            raise SalesClosed(f"Ticket sales for {self.title!r} have closed.")
        if quantity > self.seats_left:
            raise NotEnoughSeats(f"Only {self.seats_left} seat(s) left for {self.title!r}.")
        return replace(self, tickets_sold=self.tickets_sold + quantity)

    def release(self, quantity: int) -> Event:
        """Return the event with ``quantity`` seats back on sale."""
        if not 1 <= quantity <= self.tickets_sold:
            raise ValueError(f"Cannot release {quantity} of {self.tickets_sold} sold seat(s).")
        return replace(self, tickets_sold=self.tickets_sold - quantity)

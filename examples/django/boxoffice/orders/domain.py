from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from boxoffice.common.errors import DomainError, NotFound
from boxoffice.common.money import Money

MAX_TICKETS_PER_ORDER = 10


class OrderNotFound(NotFound):
    pass


class InvalidOrder(DomainError):
    pass


class OrderStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class Order:
    customer_id: int
    event_id: int
    quantity: int
    unit_price: Money
    status: OrderStatus = OrderStatus.PENDING
    id: int | None = None

    @staticmethod
    def check_quantity(quantity: int) -> None:
        if not 1 <= quantity <= MAX_TICKETS_PER_ORDER:
            raise InvalidOrder(f"Order between 1 and {MAX_TICKETS_PER_ORDER} tickets.")

    @classmethod
    def place(cls, *, customer_id: int, event_id: int, quantity: int, unit_price: Money) -> Order:
        cls.check_quantity(quantity)
        return cls(
            customer_id=customer_id, event_id=event_id, quantity=quantity, unit_price=unit_price
        )

    @property
    def total(self) -> Money:
        return self.unit_price * self.quantity

    @property
    def reference(self) -> str:
        if self.id is None:
            raise ValueError("An order has no reference until it is saved.")
        return f"order-{self.id}"

    def mark_paid(self) -> Order:
        if self.status is not OrderStatus.PENDING:
            raise InvalidOrder(f"A {self.status} order cannot be paid.")
        return replace(self, status=OrderStatus.PAID)

    def cancel(self) -> Order:
        if self.status is not OrderStatus.PENDING:
            raise InvalidOrder(f"A {self.status} order cannot be cancelled.")
        return replace(self, status=OrderStatus.CANCELLED)

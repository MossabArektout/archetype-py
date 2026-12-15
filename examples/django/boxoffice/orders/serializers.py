from dataclasses import dataclass

from .domain import Order


class InvalidPayload(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PlaceOrderRequest:
    event_id: int
    quantity: int
    card_token: str


def parse_place_order(data: object) -> PlaceOrderRequest:
    if not isinstance(data, dict):
        raise InvalidPayload("Send a JSON object.")
    event_id = data.get("event_id")
    quantity = data.get("quantity")
    card_token = data.get("card_token")
    for name, value in (("event_id", event_id), ("quantity", quantity)):
        if not isinstance(value, int) or isinstance(value, bool):
            raise InvalidPayload(f"{name} must be an integer.")
    if not isinstance(card_token, str) or not card_token:
        raise InvalidPayload("card_token must be a non-empty string.")
    return PlaceOrderRequest(event_id=event_id, quantity=quantity, card_token=card_token)


def order_to_dict(order: Order) -> dict[str, object]:
    return {
        "id": order.id,
        "event_id": order.event_id,
        "quantity": order.quantity,
        "status": order.status.value,
        "total": {"amount": str(order.total.amount), "currency": order.total.currency},
    }

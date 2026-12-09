from shop.services import orders


def create_order(payload: dict) -> dict:
    return orders.place_order(payload["items"])

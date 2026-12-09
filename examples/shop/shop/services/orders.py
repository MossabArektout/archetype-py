from shop.core import money
from shop.repositories import order_repository


def place_order(items: list[dict]) -> dict:
    total = money.total(items)
    return order_repository.save({"items": items, "total": total})

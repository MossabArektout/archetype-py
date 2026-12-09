from shop.db import session


def save(order: dict) -> dict:
    session.add(order)
    return order

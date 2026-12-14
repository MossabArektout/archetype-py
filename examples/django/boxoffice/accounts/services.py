"""What other apps and views may ask of accounts."""

from . import repositories
from .domain import Customer


def get_customer(customer_id: int) -> Customer:
    return repositories.get(customer_id)


def customer_for_user(user_id: int) -> Customer:
    return repositories.get_by_user_id(user_id)

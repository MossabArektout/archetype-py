"""The only module in this app that queries the database."""

from django.db.models import QuerySet

from . import models
from .domain import Customer, CustomerNotFound


def get(customer_id: int) -> Customer:
    return _first(models.Customer.objects.filter(pk=customer_id))


def get_by_user_id(user_id: int) -> Customer:
    return _first(models.Customer.objects.filter(user_id=user_id))


def _first(rows: QuerySet[models.Customer]) -> Customer:
    row = rows.select_related("user").first()
    if row is None:
        raise CustomerNotFound("No customer profile for this account.")
    return Customer(id=row.pk, email=row.user.email, is_verified=row.is_verified)

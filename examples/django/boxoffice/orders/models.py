from django.db import models

from .domain import OrderStatus


class Order(models.Model):
    # String references keep apps from importing each other's models.
    customer = models.ForeignKey(
        "accounts.Customer", on_delete=models.PROTECT, related_name="orders"
    )
    event = models.ForeignKey("events.Event", on_delete=models.PROTECT, related_name="orders")
    quantity = models.PositiveSmallIntegerField()
    unit_price_amount = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price_currency = models.CharField(max_length=3)
    status = models.CharField(
        max_length=16,
        choices=[(status.value, status.name.title()) for status in OrderStatus],
        default=OrderStatus.PENDING.value,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Order {self.pk} ({self.status})"

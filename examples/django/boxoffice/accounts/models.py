from django.conf import settings
from django.db import models


class Customer(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="customer"
    )
    is_verified = models.BooleanField(default=False)

    def __str__(self) -> str:
        return self.user.get_username()

"""Django admin works on ORM models directly, so it sits outside the layers."""

from django.contrib import admin

from . import models


@admin.register(models.Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ["title", "venue", "starts_at", "tickets_sold", "capacity"]
    search_fields = ["title", "venue"]
    date_hierarchy = "starts_at"

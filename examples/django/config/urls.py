from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("events/", include("boxoffice.events.urls")),
    path("orders/", include("boxoffice.orders.urls")),
]

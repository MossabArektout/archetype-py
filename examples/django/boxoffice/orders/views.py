import json

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET, require_POST

from boxoffice.accounts import services as accounts
from boxoffice.common.errors import DomainError, NotFound
from boxoffice.payments.domain import PaymentDeclined

from . import serializers, services


@require_POST
def place_order(request: HttpRequest) -> JsonResponse:
    if not request.user.is_authenticated:
        return _error("Log in to buy tickets.", status=401)
    try:
        payload = serializers.parse_place_order(json.loads(request.body))
    except (json.JSONDecodeError, serializers.InvalidPayload) as exc:
        return _error(str(exc), status=400)

    try:
        customer = accounts.customer_for_user(request.user.pk)
        order = services.place_order(
            customer_id=customer.id,
            event_id=payload.event_id,
            quantity=payload.quantity,
            card_token=payload.card_token,
        )
    except NotFound as exc:
        return _error(str(exc), status=404)
    except PaymentDeclined as exc:
        return _error(str(exc), status=402)
    except DomainError as exc:
        return _error(str(exc), status=409)
    return JsonResponse(serializers.order_to_dict(order), status=201)


@require_GET
def order_detail(request: HttpRequest, order_id: int) -> JsonResponse:
    if not request.user.is_authenticated:
        return _error("Log in to see your orders.", status=401)
    try:
        customer = accounts.customer_for_user(request.user.pk)
        order = services.get_order(order_id, customer_id=customer.id)
    except NotFound as exc:
        return _error(str(exc), status=404)
    return JsonResponse(serializers.order_to_dict(order))


def _error(message: str, *, status: int) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)

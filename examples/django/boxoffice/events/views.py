from django.http import Http404, HttpRequest, JsonResponse
from django.views.decorators.http import require_GET

from . import serializers, services
from .domain import EventNotFound


@require_GET
def event_list(request: HttpRequest) -> JsonResponse:
    events = services.upcoming_events()
    return JsonResponse({"events": [serializers.event_to_dict(event) for event in events]})


@require_GET
def event_detail(request: HttpRequest, event_id: int) -> JsonResponse:
    try:
        event = services.get_event(event_id)
    except EventNotFound as exc:
        raise Http404(str(exc)) from exc
    return JsonResponse(serializers.event_to_dict(event))

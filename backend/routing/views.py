from __future__ import annotations

import logging
import time

from django.conf import settings
from rest_framework import status
from rest_framework.decorators import api_view, throttle_classes
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from . import heatmap, planner
from .serializers import (
    GeocodeQuerySerializer,
    HeatmapRequestSerializer,
    PlanRequestSerializer,
    check_departure_window,
    resolve_departure,
)
from .services import geocoding, weather
from .services.http import UpstreamError

log = logging.getLogger(__name__)


class PlanThrottle(AnonRateThrottle):
    scope = "plan"


# Seconds a client should wait before retrying, by the quota that was hit.
RETRY_AFTER = {"minute": 60, "hour": 900, "day": 900, None: 60}


def rate_limit_detail(exc: UpstreamError) -> str:
    if exc.limit == "day":
        return f"{exc.service} daily request limit is used up for this server. It resets daily."
    if exc.limit == "hour":
        return f"{exc.service} hourly request limit is used up for this server. Try again later."
    if exc.limit == "minute":
        return f"{exc.service} free tier is busy (per-minute quota). Try again in about a minute."
    return f"{exc.service} is rate limiting requests right now. Try again shortly."


def _upstream_error(exc: UpstreamError, prefix: str = "") -> Response:
    log.warning("upstream failure: %s", exc)
    if exc.rate_limited:
        retry = RETRY_AFTER.get(exc.limit, 60)
        return Response(
            {
                "error": "upstream",
                "service": exc.service,
                "rate_limited": True,
                "limit": exc.limit,
                "retry_after": retry,
                "detail": prefix + rate_limit_detail(exc),
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"Retry-After": str(retry)},
        )
    return Response(
        {
            "error": "upstream",
            "service": exc.service,
            "detail": f"{exc.service} is not responding right now ({exc.message}).",
        },
        status=status.HTTP_502_BAD_GATEWAY,
    )


@api_view(["GET"])
def health(request: Request) -> Response:
    return Response({"ok": True, "truck_speed_factor": settings.TRUCK_SPEED_FACTOR})


@api_view(["GET"])
def geocode(request: Request) -> Response:
    s = GeocodeQuerySerializer(data=request.query_params)
    s.is_valid(raise_exception=True)
    try:
        results = geocoding.search(s.validated_data["q"], s.validated_data["limit"])
    except UpstreamError as exc:
        return _upstream_error(exc)
    return Response({"results": results})


@api_view(["POST"])
@throttle_classes([PlanThrottle])
def plan(request: Request) -> Response:
    s = PlanRequestSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    data = s.validated_data
    o, d = data["origin"], data["destination"]
    try:
        tz = data["timezone"] or weather.resolve_timezone(o["lat"], o["lon"])
        departure = resolve_departure(data["departure"], tz)
        check_departure_window(departure)
        started = time.perf_counter()
        result = planner.plan_trip(
            planner.TripRequest(
                origin=(o["lat"], o["lon"]),
                destination=(d["lat"], d["lon"]),
                origin_name=o["name"] or f"{o['lat']:.3f}, {o['lon']:.3f}",
                destination_name=d["name"] or f"{d['lat']:.3f}, {d['lon']:.3f}",
                departure_utc=departure,
                timezone=tz,
                load_lb=data["load_lb"],
                interval_mi=int(data["interval_mi"]),
            )
        )
    except UpstreamError as exc:
        return _upstream_error(exc)
    result["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
    return Response(result)


@api_view(["POST"])
@throttle_classes([PlanThrottle])
def heat(request: Request) -> Response:
    s = HeatmapRequestSerializer(data=request.data)
    s.is_valid(raise_exception=True)
    data = s.validated_data
    try:
        result = heatmap.build_heatmap(data["routes"], data["departure"], data["load_lb"])
    except UpstreamError as exc:
        # The route plan does not depend on the heatmap, so say so plainly.
        response = _upstream_error(exc, prefix="Weather heatmap unavailable right now; the route plan is unaffected. ")
        response.data["heatmap_unavailable"] = True
        return response
    return Response(result)

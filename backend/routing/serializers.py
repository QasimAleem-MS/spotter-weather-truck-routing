"""Typed request validation for the public API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from rest_framework import serializers

INTERVALS = (10, 25, 50)


class PlaceSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lon = serializers.FloatField(min_value=-180, max_value=180)


class PlanRequestSerializer(serializers.Serializer):
    origin = PlaceSerializer()
    destination = PlaceSerializer()
    departure = serializers.CharField(
        help_text="ISO 8601. With an offset or Z it is absolute; without one it is local time at the origin."
    )
    load_lb = serializers.FloatField(min_value=0, max_value=200_000)
    interval_mi = serializers.ChoiceField(choices=INTERVALS, default=25)
    timezone = serializers.CharField(required=False, allow_blank=True, default="")

    def validate_departure(self, value: str) -> datetime:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise serializers.ValidationError("Use ISO 8601, for example 2026-12-17T06:00.") from exc
        return dt

    def validate_timezone(self, value: str) -> str:
        if not value:
            return ""
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise serializers.ValidationError("Unknown IANA timezone.") from exc
        return value

    def validate(self, attrs):
        o, d = attrs["origin"], attrs["destination"]
        if abs(o["lat"] - d["lat"]) < 1e-3 and abs(o["lon"] - d["lon"]) < 1e-3:
            raise serializers.ValidationError({"destination": "Origin and destination are the same place."})
        return attrs


def resolve_departure(dt: datetime, tz_name: str) -> datetime:
    """Naive datetimes are local time at the origin; return an aware UTC value."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(tz_name or "UTC"))
    return dt.astimezone(UTC).replace(second=0, microsecond=0)


def check_departure_window(dt_utc: datetime, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    if dt_utc < now - timedelta(hours=settings.DEPARTURE_PAST_HOURS):
        raise serializers.ValidationError({"departure": "Departure is in the past. Pick a time from now onward."})
    if dt_utc > now + timedelta(days=settings.DEPARTURE_MAX_DAYS):
        days = settings.DEPARTURE_MAX_DAYS
        msg = f"Forecasts are only reliable {days} days out. Pick an earlier departure."
        raise serializers.ValidationError({"departure": msg})


class LatLonField(serializers.ListField):
    child = serializers.FloatField()

    def to_internal_value(self, data):
        values = super().to_internal_value(data)
        if len(values) < 2:
            raise serializers.ValidationError("Each point is [lat, lon].")
        lat, lon = values[0], values[1]
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise serializers.ValidationError("Point out of range.")
        return (lat, lon)


class HeatmapRequestSerializer(serializers.Serializer):
    departure = serializers.DateTimeField(help_text="Absolute ISO 8601 (as returned by /api/plan).")
    load_lb = serializers.FloatField(min_value=0, max_value=200_000)
    routes = serializers.ListField(
        child=serializers.ListField(child=LatLonField(), min_length=2, max_length=800),
        min_length=1,
        max_length=3,
    )

    def validate_departure(self, value: datetime) -> datetime:
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class GeocodeQuerySerializer(serializers.Serializer):
    q = serializers.CharField(min_length=2, max_length=120)
    limit = serializers.IntegerField(min_value=1, max_value=10, default=6)

"""Hourly forecast client: Open-Meteo first, MET Norway as a free fallback.

* Queried in Open-Meteo's metric defaults (wind km/h, rain and showers mm,
  snowfall cm) and converted in :mod:`routing.domain.units`, so units are
  never implicit.
* Coordinates are rounded to 0.1 degree (about 11 km, close to the model grid
  spacing) before requesting. That makes the cache key exact and lets nearby
  checkpoints share one forecast.
* Many coordinates go in one request (comma-separated lists); batches run in
  parallel and every point's series is cached on its own.
* Times are requested in GMT, so hour indexing is pure UTC arithmetic.

Fallback: MET Norway Locationforecast
-------------------------------------
Open-Meteo's free tier is shared per IP, so on cloud hosts (Render and the
like) it often answers 429 "Daily API request limit exceeded". When it fails,
the missing points are read from MET Norway's free Locationforecast 2.0
``compact`` product (no key, one point per request, identifying User-Agent
required). Following MET's terms, requests are snapped to a 0.25 degree
lattice so a whole trip needs few of them, run with modest concurrency, and
every answer is cached. After a rate limit, Open-Meteo is skipped for a while
(a small circuit breaker) instead of being asked again on every request.
MET data is CC BY 4.0: "Data from The Norwegian Meteorological Institute".

Reading a series at an ETA
--------------------------
Open-Meteo precipitation and snowfall values are *sums over the preceding
hour* (the value stamped 14:00 covers 13:00-14:00). For an ETA of 13:20 the
truck is inside the 13:00-14:00 hour, so rain and snow use the value stamped
at the *next* full hour (ceil). Wind is an instantaneous value, so it uses
the *nearest* hour.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.cache import cache

from ..domain.geo import LatLon
from ..domain.units import c_to_f, cm_to_in, kmh_to_mph, mm_to_in, ms_to_mph
from .http import UpstreamError, get_json

log = logging.getLogger(__name__)

HOURLY_VARS = "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall,temperature_2m,weather_code"
BATCH_SIZE = 60


def round_point(p: LatLon) -> LatLon:
    return (round(p[0], 1), round(p[1], 1))


@dataclass
class Reading:
    wind_mph: float | None
    gust_mph: float | None
    rain_in: float | None
    snow_in: float | None
    temp_f: float | None
    weather_code: int | None
    wind_time: datetime
    precip_time: datetime
    source: str = "Open-Meteo"


@dataclass
class HourlySeries:
    start_epoch: int  # epoch seconds of the first hourly value (UTC, on the hour)
    wind_mph: list[float | None]
    gust_mph: list[float | None]
    rain_in: list[float | None]
    snow_in: list[float | None]
    temp_f: list[float | None]
    weather_code: list[int | None]
    source: str = "Open-Meteo"

    def _get(self, arr: list, idx: int):
        if 0 <= idx < len(arr):
            return arr[idx]
        return None

    def index_nearest(self, when: datetime) -> int:
        return round((when.timestamp() - self.start_epoch) / 3600)

    def index_hour_ending(self, when: datetime) -> int:
        return math.ceil((when.timestamp() - self.start_epoch) / 3600 - 1e-9)

    def at(self, when: datetime) -> Reading:
        wi = self.index_nearest(when)
        pi = self.index_hour_ending(when)
        return Reading(
            wind_mph=self._get(self.wind_mph, wi),
            gust_mph=self._get(self.gust_mph, wi),
            rain_in=self._get(self.rain_in, pi),
            snow_in=self._get(self.snow_in, pi),
            temp_f=self._get(self.temp_f, wi),
            weather_code=self._get(self.weather_code, wi),
            wind_time=datetime.fromtimestamp(self.start_epoch + wi * 3600, UTC),
            precip_time=datetime.fromtimestamp(self.start_epoch + pi * 3600, UTC),
            source=self.source,
        )


def forecast_window(departure_utc: datetime) -> tuple[date, date]:
    """Day range requested for a trip: departure day through +3 days covers the
    longest US truck trip plus the 48-hour heatmap horizon."""
    start = departure_utc.astimezone(UTC).date()
    return start, start + timedelta(days=3)


def _key(p: LatLon, start: date, end: date) -> str:
    return f"wx:{p[0]:.1f}:{p[1]:.1f}:{start.isoformat()}:{end.isoformat()}"


PRIMARY = "Open-Meteo"
FALLBACK = "MET Norway"
_BLOCK_KEY = "wx:open-meteo-blocked"
# How long Open-Meteo is skipped after it says a quota is used up. A daily
# limit is re-tested every 15 minutes (one cheap request), not every trip.
BLOCK_SECONDS = {"minute": 60, "hour": 15 * 60, "day": 15 * 60, None: 120}
MET_LATTICE_DEG = 0.25
MET_WORKERS = 4


def _sum(a: float | None, b: float | None) -> float | None:
    if a is None and b is None:
        return None
    return (a or 0.0) + (b or 0.0)


def _parse_series(block: dict) -> HourlySeries:
    h = block["hourly"]
    times = h["time"]
    start = int(datetime.fromisoformat(times[0]).replace(tzinfo=UTC).timestamp())
    n = len(times)

    def col(name: str) -> list:
        return (h.get(name) or [None] * n)[:n]

    rain_mm = [_sum(r, s) for r, s in zip(col("rain"), col("showers"), strict=True)]
    return HourlySeries(
        start_epoch=start,
        wind_mph=[kmh_to_mph(v) for v in col("wind_speed_10m")],
        gust_mph=[kmh_to_mph(v) for v in col("wind_gusts_10m")],
        rain_in=[mm_to_in(v) for v in rain_mm],
        snow_in=[cm_to_in(v) for v in col("snowfall")],
        temp_f=[c_to_f(v) for v in col("temperature_2m")],
        weather_code=col("weather_code"),
    )


def _fetch_batch(points: Sequence[LatLon], start: date, end: date) -> dict[LatLon, HourlySeries]:
    params = {
        "latitude": ",".join(f"{p[0]:.1f}" for p in points),
        "longitude": ",".join(f"{p[1]:.1f}" for p in points),
        "hourly": HOURLY_VARS,
        "timezone": "GMT",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    if settings.OPEN_METEO_API_KEY:
        params["apikey"] = settings.OPEN_METEO_API_KEY
    data = get_json("Open-Meteo", f"{settings.OPEN_METEO_URL}/v1/forecast", params, timeout=30)
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(points):
        raise UpstreamError("Open-Meteo", f"expected {len(points)} locations, got {len(blocks)}")
    out: dict[LatLon, HourlySeries] = {}
    for p, block in zip(points, blocks, strict=True):
        if "hourly" not in block:
            continue
        series = _parse_series(block)
        out[p] = series
        cache.set(_key(p, start, end), series, settings.WEATHER_CACHE_SECONDS)
    return out


def primary_blocked() -> bool:
    """True while Open-Meteo is being skipped after a rate limit."""
    return bool(cache.get(_BLOCK_KEY))


def _block_primary(exc: UpstreamError) -> None:
    if exc.rate_limited:
        cache.set(_BLOCK_KEY, exc.limit or "unknown", BLOCK_SECONDS.get(exc.limit, 120))


def _fetch_open_meteo(
    missing: list[LatLon], start: date, end: date
) -> tuple[dict[LatLon, HourlySeries], list[LatLon], UpstreamError | None]:
    """Fetch from Open-Meteo in parallel batches. Returns what arrived, the
    points still missing, and the first error seen (if any)."""
    batches = [missing[i : i + BATCH_SIZE] for i in range(0, len(missing), BATCH_SIZE)]
    got: dict[LatLon, HourlySeries] = {}
    error: UpstreamError | None = None

    def run(batch: list[LatLon]):
        try:
            return _fetch_batch(batch, start, end), None
        except UpstreamError as exc:
            return {}, exc

    with ThreadPoolExecutor(max_workers=min(4, len(batches))) as pool:
        for part, exc in pool.map(run, batches):
            got.update(part)
            if exc is not None and error is None:
                error = exc
    return got, [p for p in missing if p not in got], error


def met_point(p: LatLon) -> LatLon:
    """MET request point: a 0.25 degree lattice (at most 2 decimals, well
    inside MET's 4-decimal limit) so nearby checkpoints share one request."""
    g = MET_LATTICE_DEG
    return (round(round(p[0] / g) * g, 2), round(round(p[1] / g) * g, 2))


def _met_key(q: LatLon, start: date, end: date) -> str:
    return f"met:{q[0]:.2f}:{q[1]:.2f}:{start.isoformat()}:{end.isoformat()}"


# MET symbol codes (suffixes _day/_night/_polartwilight removed) mapped to the
# nearest WMO weather code Open-Meteo would report. Approximate by design.
_MET_TO_WMO = {
    "clearsky": 0,
    "fair": 1,
    "partlycloudy": 2,
    "cloudy": 3,
    "fog": 45,
    "lightrain": 61,
    "rain": 63,
    "heavyrain": 65,
    "lightrainshowers": 80,
    "rainshowers": 81,
    "heavyrainshowers": 82,
    "lightsleet": 66,
    "sleet": 67,
    "heavysleet": 67,
    "lightsleetshowers": 66,
    "sleetshowers": 67,
    "heavysleetshowers": 67,
    "lightsnow": 71,
    "snow": 73,
    "heavysnow": 75,
    "lightsnowshowers": 85,
    "snowshowers": 85,
    "heavysnowshowers": 86,
}


def met_symbol_to_wmo(symbol: str | None) -> int | None:
    if not symbol:
        return None
    base = symbol.split("_")[0]
    if "thunder" in base:
        return 95
    return _MET_TO_WMO.get(base)


def _is_snow(temp_c: float | None, symbol: str | None) -> bool:
    return (temp_c is not None and temp_c <= 0.0) or bool(symbol and "snow" in symbol)


def parse_met(data: dict, start: date, end: date) -> HourlySeries:
    """MET Locationforecast ``compact`` JSON to the same hourly series as
    Open-Meteo, on a UTC grid from ``start`` 00:00 through ``end`` 23:00.

    * Wind m/s to mph; gusts when ``wind_speed_of_gust`` is present.
    * ``next_1_hours.precipitation_amount`` (mm, liquid) covers t to t+1h, so it
      is stamped at the hour ending t+1h, like Open-Meteo sums.
    * Beyond about 60 hours MET steps every 6 hours: instant values are held
      until the next step and ``next_6_hours`` precipitation is spread evenly.
    * Precipitation counts as snow when air temperature is at or below 0 C or
      the symbol says snow; snow depth uses the usual 10:1 ratio (1 mm water
      is about 1 cm of snow), the same unit as Open-Meteo ``snowfall``.
    """
    start_epoch = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
    n = 24 * ((end - start).days + 1)
    wind: list[float | None] = [None] * n
    gust: list[float | None] = [None] * n
    rain: list[float | None] = [None] * n
    snow: list[float | None] = [None] * n
    temp: list[float | None] = [None] * n
    code: list[int | None] = [None] * n

    steps = (data.get("properties") or {}).get("timeseries") or []
    parsed = []
    for step in steps:
        try:
            t = datetime.fromisoformat(step["time"].replace("Z", "+00:00"))
        except (KeyError, ValueError):
            continue
        parsed.append((round((t.timestamp() - start_epoch) / 3600), step.get("data") or {}))
    parsed.sort(key=lambda x: x[0])

    for k, (i, d) in enumerate(parsed):
        nxt = parsed[k + 1][0] if k + 1 < len(parsed) else i + 1
        span = max(1, min(6, nxt - i))
        inst = (d.get("instant") or {}).get("details") or {}
        temp_c = inst.get("air_temperature")
        one = d.get("next_1_hours")
        six = d.get("next_6_hours")
        block = one or six or {}
        symbol = (block.get("summary") or {}).get("symbol_code")
        amount = (block.get("details") or {}).get("precipitation_amount")
        hours = 1 if one else 6
        per_hour = None if amount is None else amount / hours
        as_snow = _is_snow(temp_c, symbol)
        for h in range(span):
            idx = i + h
            if 0 <= idx < n:
                wind[idx] = ms_to_mph(inst.get("wind_speed"))
                gust[idx] = ms_to_mph(inst.get("wind_speed_of_gust"))
                temp[idx] = c_to_f(temp_c)
                code[idx] = met_symbol_to_wmo(symbol)
        for h in range(1, (span if not one else 1) + 1):
            idx = i + h  # hour-ending stamp, as with Open-Meteo sums
            if 0 <= idx < n and per_hour is not None:
                rain[idx] = 0.0 if as_snow else mm_to_in(per_hour)
                snow[idx] = cm_to_in(per_hour) if as_snow else 0.0
    return HourlySeries(start_epoch, wind, gust, rain, snow, temp, code, source=FALLBACK)


def _fetch_met(q: LatLon, start: date, end: date) -> HourlySeries:
    key = _met_key(q, start, end)
    hit = cache.get(key)
    if hit is not None:
        return hit
    data = get_json(
        FALLBACK,
        settings.MET_NORWAY_URL,
        {"lat": f"{q[0]:.2f}", "lon": f"{q[1]:.2f}"},
        timeout=20,
        retries=1,
        headers={"User-Agent": settings.MET_NORWAY_USER_AGENT},
    )
    if not isinstance(data, dict) or "properties" not in data:
        raise UpstreamError(FALLBACK, "unexpected response")
    series = parse_met(data, start, end)
    cache.set(key, series, settings.WEATHER_CACHE_SECONDS)
    return series


def fetch_fallback(points: Sequence[LatLon], start: date, end: date) -> dict[LatLon, HourlySeries]:
    """Series for each (0.1 degree) point from MET Norway, one request per
    0.25 degree lattice cell. Points whose request fails are left out; if every
    request fails the first error is raised."""
    groups: dict[LatLon, list[LatLon]] = {}
    for p in points:
        groups.setdefault(met_point(p), []).append(p)
    result: dict[LatLon, HourlySeries] = {}
    errors: list[UpstreamError] = []

    def run(q: LatLon):
        try:
            return q, _fetch_met(q, start, end), None
        except UpstreamError as exc:
            return q, None, exc

    with ThreadPoolExecutor(max_workers=min(MET_WORKERS, max(1, len(groups)))) as pool:
        for q, series, exc in pool.map(run, list(groups)):
            if series is None:
                errors.append(exc)
                continue
            for p in groups[q]:
                result[p] = series
                cache.set(_key(p, start, end), series, settings.WEATHER_CACHE_SECONDS)
    if groups and not result and errors:
        raise errors[0]
    log.info("weather fallback: %s points via %s MET requests, %s failed", len(points), len(groups), len(errors))
    return result


def fallback_request_count(points: Iterable[LatLon]) -> int:
    """How many MET requests a set of points needs (before caching)."""
    return len({met_point(round_point(p)) for p in points})


class FallbackTooLarge(UpstreamError):
    """The primary source is rate limited and the point set is too big to
    send to the fallback politely."""


def get_series(
    points: Iterable[LatLon], start: date, end: date, fallback_limit: int | None = None
) -> dict[LatLon, HourlySeries]:
    """Hourly series for every (rounded) point, from cache where possible,
    then Open-Meteo, then MET Norway for whatever is still missing.

    ``fallback_limit`` caps how many MET requests this call may make; above it
    :class:`FallbackTooLarge` is raised so the caller can shrink its request.
    """
    wanted = sorted({round_point(p) for p in points})
    result: dict[LatLon, HourlySeries] = {}
    missing: list[LatLon] = []
    if wanted:
        cached = cache.get_many([_key(p, start, end) for p in wanted])
        for p in wanted:
            s = cached.get(_key(p, start, end))
            if s is not None:
                result[p] = s
            else:
                missing.append(p)
    n_missing = len(missing)
    error: UpstreamError | None = None
    if missing:
        blocked = cache.get(_BLOCK_KEY)
        if blocked:
            limit = blocked if blocked in ("minute", "hour", "day") else None
            error = UpstreamError(PRIMARY, "rate limited (skipping for now)", rate_limited=True, limit=limit)
        else:
            got, missing, error = _fetch_open_meteo(missing, start, end)
            result.update(got)
            if error is not None:
                log.warning("%s failed (%s); %s points left for %s", PRIMARY, error, len(missing), FALLBACK)
                _block_primary(error)
    if missing:
        if fallback_limit is not None:
            need = len({met_point(p) for p in missing})
            if need > fallback_limit:
                raise FallbackTooLarge(
                    PRIMARY,
                    (error.message if error else "rate limited") + f"; fallback would need {need} requests",
                    rate_limited=True,
                    limit=error.limit if error else None,
                )
        try:
            result.update(fetch_fallback(missing, start, end))
        except UpstreamError as fb_exc:
            log.warning("%s fallback failed: %s", FALLBACK, fb_exc)
            # Report the primary's rate limit when there was one: that is the
            # root cause and the message a user can act on.
            raise (error or fb_exc) from fb_exc
    log.info("weather: %s points, %s from cache, %s fetched", len(wanted), len(wanted) - n_missing, n_missing)
    return result


def resolve_timezone(lat: float, lon: float) -> str:
    """IANA timezone of a coordinate, via Open-Meteo's ``timezone=auto``."""
    p = round_point((lat, lon))
    key = f"tz:{p[0]:.1f}:{p[1]:.1f}"
    hit = cache.get(key)
    if hit:
        return hit
    if primary_blocked():
        tz = _timezone_fallback(p) or "UTC"
        if tz != "UTC":
            cache.set(key, tz, 30 * 24 * 3600)
        return tz
    try:
        data = get_json(
            "Open-Meteo",
            f"{settings.OPEN_METEO_URL}/v1/forecast",
            {"latitude": p[0], "longitude": p[1], "timezone": "auto", "current": "temperature_2m"},
            timeout=8,
            retries=1,
        )
        tz = data.get("timezone") or ""
    except UpstreamError as exc:
        _block_primary(exc)
        tz = ""
    if not tz:
        tz = _timezone_fallback(p)
    if not tz:
        return "UTC"
    cache.set(key, tz, 30 * 24 * 3600)
    return tz


def _timezone_fallback(p: LatLon) -> str:
    """Timezone from timeapi.io (free, no key) when Open-Meteo cannot answer,
    so a local departure time is not silently read as UTC."""
    try:
        data = get_json(
            "timeapi.io",
            f"{settings.TIMEZONE_FALLBACK_URL}/api/timezone/coordinate",
            {"latitude": p[0], "longitude": p[1]},
            timeout=8,
            retries=1,
        )
    except UpstreamError:
        return ""
    tz = data.get("timeZone") if isinstance(data, dict) else None
    if not tz:
        return ""
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return ""
    return tz

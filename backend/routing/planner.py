"""Trip planning pipeline: routes -> checkpoints -> weather at ETA -> risk ->
segments -> ranking -> JSON-ready payload. All decisions are delegated to the
pure modules in :mod:`routing.domain`; this module only wires them together.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.conf import settings

from . import pk_roads
from .domain import ranking
from .domain.geo import LatLon, Sample, cumulative, point_at, sample_every, simplify
from .domain.risk import Risk, assess
from .domain.units import m_to_mi
from .services import osrm, weather

ROUTE_LETTERS = "ABC"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TripRequest:
    origin: LatLon
    destination: LatLon
    origin_name: str
    destination_name: str
    departure_utc: datetime
    timezone: str
    load_lb: float
    interval_mi: int


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _fmt_duration(seconds: float) -> str:
    h, m = divmod(round(seconds / 60), 60)
    return f"{h}h {m:02d}m"


@dataclass
class _Track:
    """A route with cumulative miles and *truck* seconds at every vertex."""

    raw: osrm.RawRoute
    cum_mi: list[float]
    cum_s: list[float]


def _track(raw: osrm.RawRoute, factor: float) -> _Track:
    cum_mi = cumulative([m_to_mi(m) for m in raw.seg_m])
    cum_s = cumulative([s * factor for s in raw.seg_s])
    return _Track(raw, cum_mi, cum_s)


def _checkpoint_payload(i: int, n: int, s: Sample, dep: datetime, reading: weather.Reading | None, load: float) -> dict:
    eta = dep + timedelta(seconds=s.seconds)
    r = reading
    a = assess(
        r.wind_mph if r else None,
        r.rain_in if r else None,
        r.snow_in if r else None,
        load,
    )
    return {
        "index": i,
        "kind": "origin" if i == 0 else ("destination" if i == n - 1 else "checkpoint"),
        "mile": round(s.mile, 1),
        "lat": round(s.lat, 5),
        "lon": round(s.lon, 5),
        "eta": _iso(eta),
        "hours": round(s.seconds / 3600, 3),
        "weather": {
            "wind_mph": r.wind_mph if r else None,
            "gust_mph": r.gust_mph if r else None,
            "rain_in": r.rain_in if r else None,
            "snow_in": r.snow_in if r else None,
            "temp_f": r.temp_f if r else None,
            "weather_code": r.weather_code if r else None,
            "wind_hour": _iso(r.wind_time) if r else None,
            "precip_hour": _iso(r.precip_time) if r else None,
            "source": r.source if r else None,
        },
        "risk": {
            "level": a.level.key,
            "label": a.level.label,
            "score": int(a.level),
            "wind": a.wind_level.key,
            "rain": a.rain_level.key,
            "snow": a.snow_level.key,
            "load_rule": a.load_override.key if a.load_override is not None else None,
            "drivers": list(a.drivers),
            "reasons": list(a.reasons),
            "data_complete": a.data_complete,
        },
        "_level": a.level,
    }


def _geometry(t: _Track) -> list[list[float]]:
    keep = simplify(t.raw.coords, settings.GEOMETRY_TOLERANCE_DEG)
    return [
        [round(t.raw.coords[i][0], 5), round(t.raw.coords[i][1], 5), round(t.cum_mi[i], 2), round(t.cum_s[i] / 3600, 4)]
        for i in keep
    ]


def distinct_via_labels(road_lists: list[list[str]], size: int = 2) -> list[str]:
    """Label each route by its main roads, preferring roads the other routes
    do not use so two cards never read the same."""
    labels = []
    for i, roads in enumerate(road_lists):
        others = {r for j, lst in enumerate(road_lists) if j != i for r in lst[:size]}
        unique = [r for r in roads if r not in others]
        main = roads[:1]
        picked = list(dict.fromkeys(main + unique))[:size]
        if len(picked) < size:
            picked = list(dict.fromkeys(picked + roads))[:size]
        labels.append(" · ".join(picked) or "Local roads")
    return labels


def plan_trip(req: TripRequest) -> dict:
    factor = settings.TRUCK_SPEED_FACTOR
    raws = osrm.get_route_options(req.origin, req.destination, want=3)
    tracks = [_track(r, factor) for r in raws]
    samples = [sample_every(t.raw.coords, t.cum_mi, t.cum_s, req.interval_mi) for t in tracks]

    start, end = weather.forecast_window(req.departure_utc)
    # Pakistan road feeds (PMD fog, NHMP advisories) load beside the weather.
    # They are optional: any failure leaves pk as None or a state that says why.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pk_future = pool.submit(_pk_context, [t.raw.coords for t in tracks])
        series = weather.get_series(((s.lat, s.lon) for route in samples for s in route), start, end)
        pk = pk_future.result()

    via_labels = distinct_via_labels([t.raw.via_roads for t in tracks])
    routes: list[dict] = []
    stats: list[ranking.RouteStats] = []
    for idx, (t, smp) in enumerate(zip(tracks, samples, strict=True)):
        cps = []
        for i, s in enumerate(smp):
            ser = series.get(weather.round_point((s.lat, s.lon)))
            eta = req.departure_utc + timedelta(seconds=s.seconds)
            cps.append(
                _checkpoint_payload(i, len(smp), s, req.departure_utc, ser.at(eta) if ser else None, req.load_lb)
            )
        levels: list[Risk] = [c.pop("_level") for c in cps]
        road_extras = None
        if pk is not None:
            try:
                levels, road_extras = pk_roads.apply_to_route(
                    pk, t.raw.coords, t.cum_mi, t.cum_s, cps, req.departure_utc
                )
            except Exception:
                log.exception("applying Pakistan road feeds failed; route %s keeps weather-only risk", idx)
        segs = ranking.attribute_segments([c["mile"] for c in cps], levels, t.cum_mi[-1])
        st = ranking.route_stats(segs, t.cum_s[-1])
        stats.append(st)
        routes.append(
            {
                "id": ROUTE_LETTERS[idx],
                "name": f"Route {ROUTE_LETTERS[idx]}",
                "via": via_labels[idx],
                "source": t.raw.source,
                "distance_mi": round(t.cum_mi[-1], 1),
                "car_duration_s": round(t.raw.duration_s),
                "duration_s": round(t.cum_s[-1]),
                "duration_text": _fmt_duration(t.cum_s[-1]),
                "arrival": _iso(req.departure_utc + timedelta(seconds=t.cum_s[-1])),
                "stats": {
                    "miles": {lvl.key: round(st.miles_by_level[lvl], 1) for lvl in Risk},
                    "no_travel_mi": round(st.no_travel_mi, 1),
                    "severe_mi": round(st.severe_mi, 1),
                    "high_mi": round(st.high_mi, 1),
                    "avg_risk": round(st.avg_risk, 3),
                    "max_level": max(levels).key if levels else "low",
                    "unsafe": st.unsafe,
                    "incomplete_checkpoints": sum(1 for c in cps if not c["risk"]["data_complete"]),
                },
                "geometry": _geometry(t),
                "checkpoints": cps,
                "segments": [
                    {
                        "start_mi": round(s.start_mi, 2),
                        "end_mi": round(s.end_mi, 2),
                        "start_h": round(point_at(t.raw.coords, t.cum_mi, t.cum_s, s.start_mi).seconds / 3600, 3),
                        "end_h": round(point_at(t.raw.coords, t.cum_mi, t.cum_s, s.end_mi).seconds / 3600, 3),
                        "level": s.level.key,
                        "checkpoint": s.checkpoint,
                    }
                    for s in segs
                ],
            }
        )
        if road_extras is not None:
            routes[-1].update(road_extras)

    order = ranking.rank(stats)
    for pos, i in enumerate(order):
        routes[i]["rank"] = pos + 1
        routes[i]["recommended"] = pos == 0
    best_i = order[0]
    best = routes[best_i]
    for i in order[1:]:
        routes[i]["verdict"] = ranking.explain_pair(best["name"], stats[best_i], routes[i]["name"], stats[i])
    best["verdict"] = "Recommended"

    result = {
        "origin": {"name": req.origin_name, "lat": req.origin[0], "lon": req.origin[1]},
        "destination": {"name": req.destination_name, "lat": req.destination[0], "lon": req.destination[1]},
        "departure": _iso(req.departure_utc),
        "timezone": req.timezone,
        "load_lb": req.load_lb,
        "interval_mi": req.interval_mi,
        "truck_speed_factor": factor,
        "routes": routes,
        "recommendation": _recommendation(routes, stats, order),
        "warnings": _warnings(routes),
        "weather_sources": sorted({s.source for s in series.values()}),
        "generated_at": _iso(datetime.now(UTC)),
    }
    if pk is not None:
        result["road_feeds"] = pk_roads.feeds_payload(pk, routes)
        result["warnings"] += pk_roads.feed_warnings(pk) + _road_alert_warnings(routes, best)
    return result


def _pk_context(route_coords):
    try:
        return pk_roads.fetch_context(route_coords)
    except Exception:
        log.exception("Pakistan road feeds failed")
        return pk_roads.unavailable_context(route_coords)


def _road_alert_warnings(routes: list[dict], best: dict) -> list[str]:
    """One line per NHMP alert on the recommended route that raises risk to
    High or above (a closure, or a closure with a diversion onto another road)."""
    out = []
    for a in best.get("road_alerts", []):
        if a["level"] in ("high", "severe", "no_travel"):
            line = f"{best['name']}: NHMP reports {a['label']} near mile {a['start_mi']:.0f}."
            if line not in out:
                out.append(line)
    return out


def _recommendation(routes: list[dict], stats: list[ranking.RouteStats], order: list[int]) -> dict:
    b = order[0]
    best, st = routes[b], stats[b]
    reasons = [
        f"{st.severe_mi:.0f} Severe mi and {st.high_mi:.0f} High mi, average risk {st.avg_risk:.2f} "
        f"over {best['distance_mi']:.0f} mi, {best['duration_text']} truck time."
    ]
    reasons += [ranking.explain_pair(best["name"], st, routes[i]["name"], stats[i]) for i in order[1:]]
    if st.unsafe:
        headline = (
            f"Every option crosses No Travel conditions. {best['name']} is the least exposed; "
            "consider delaying departure."
        )
    elif all(s.severe_mi == 0 and s.high_mi == 0 and s.avg_risk == 0 for s in stats) and len(order) > 1:
        headline = f"{best['name']} recommended: no weather risk on any route, so the fastest one wins."
    else:
        headline = f"{best['name']} is the safest balance of weather risk and travel time."
    return {
        "route_id": best["id"],
        "headline": headline,
        "reasons": reasons,
        "tradeoff": _tradeoff(routes, stats, order),
        "criteria": [
            "No Travel miles (any = unsafe, ranked last)",
            "Fewest Severe miles",
            "Fewest High miles",
            "Lowest average risk",
            "Shortest travel time",
        ],
    }


def _tradeoff(routes: list[dict], stats: list[ranking.RouteStats], order: list[int]) -> str | None:
    """The spec ranks average risk above travel time, so a much slower route can
    win on Moderate conditions alone. Keep that ranking, but tell the dispatcher
    when the fastest route has the same Severe and High exposure."""
    b = order[0]
    f = min(range(len(stats)), key=lambda i: stats[i].duration_s)
    if f == b or stats[f].unsafe:
        return None
    if ranking.deciding_criterion(stats[b], stats[f]) != "avg_risk":
        return None
    saved = stats[b].duration_s - stats[f].duration_s
    if saved < 30 * 60:
        return None
    return (
        f"{routes[f]['name']} is {_fmt_duration(saved)} faster with the same Severe and High mileage "
        f"(average risk {stats[f].avg_risk:.2f}, Moderate conditions only). "
        f"If the schedule is tight it is a reasonable call."
    )


def _warnings(routes: list[dict]) -> list[str]:
    out = []
    if len(routes) < 3:
        out.append(f"Only {len(routes)} distinct route(s) exist between these points; showing all of them.")
    missing = sum(r["stats"]["incomplete_checkpoints"] for r in routes)
    if missing:
        out.append(f"{missing} checkpoint(s) had no forecast for their ETA (beyond the forecast window).")
    return out

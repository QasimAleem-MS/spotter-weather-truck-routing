"""Apply the Pakistan road feeds (PMD fog, NHMP advisories) to planned routes.

Only routes that touch Pakistan reach this module; everything else is planned
exactly as before. The feed data are fetched once per request (see
:mod:`routing.services.pk_feeds`), then for each route:

1. **PMD fog.** Each PMD sector is a polyline in ``data/pk_fog_sectors.json``.
   A route *travels* a sector when at least 60% of the sector lies within
   2 km of it (``domain.corridor``). The sector's fog level for the 3-hour
   window containing each affected checkpoint's ETA (Pakistan time) sets a
   floor on that checkpoint's risk: Shallow -> Moderate, Moderate -> High,
   Dense -> Severe.
2. **NHMP advisories.** An advisory matches when its start (and end) point
   lies within 1 km of the route, it applies to the direction of travel, and
   it is active at the ETA. Its effect (``domain.nhmp.effect``) also sets a
   floor: No Travel for a full closure with no diversion, High for a closure
   with a diversion onto another road; lane closures, contraflows and road
   works are shown as warnings without changing risk.

Floors combine with the weather level by ``max``: a feed can only raise risk.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from .domain import corridor, nhmp, pmd_fog
from .domain.geo import LatLon, point_at
from .domain.risk import Risk
from .services import pk_feeds

log = logging.getLogger(__name__)

SECTORS_FILE = Path(__file__).resolve().parent / "data" / "pk_fog_sectors.json"
PKT = timedelta(hours=5)


@dataclass(frozen=True)
class SectorGeo:
    road: str
    sector: str
    lines: tuple[tuple[LatLon, ...], ...]
    bbox: tuple[float, float, float, float]  # min_lat, min_lon, max_lat, max_lon


@lru_cache(maxsize=1)
def sector_table() -> dict[tuple[str, frozenset[str]], SectorGeo]:
    raw = json.loads(SECTORS_FILE.read_text())
    out: dict[tuple[str, frozenset[str]], SectorGeo] = {}
    for s in raw["sectors"]:
        key = pmd_fog.sector_key(s["road"], s["sector"])
        lines = tuple(tuple((float(p[0]), float(p[1])) for p in ln) for ln in s["lines"])
        pts = [p for ln in lines for p in ln]
        bbox = (
            min(p[0] for p in pts),
            min(p[1] for p in pts),
            max(p[0] for p in pts),
            max(p[1] for p in pts),
        )
        if key is not None:
            out[key] = SectorGeo(s["road"], s["sector"], lines, bbox)
    return out


@dataclass
class PkContext:
    fog: pk_feeds.FeedState
    nhmp: pk_feeds.FeedState
    unmapped: set[str] = field(default_factory=set)


def fetch_context(route_coords: list[list[LatLon]], now: datetime | None = None) -> PkContext | None:
    """Feeds for a request, or ``None`` when no route touches Pakistan."""
    if not any(corridor.touches_pakistan(c) for c in route_coords):
        return None
    fog, adv = pk_feeds.get_all(now)
    return PkContext(fog, adv)


def unavailable_context(route_coords: list[list[LatLon]]) -> PkContext | None:
    """Used when fetching the feeds crashed outright: say so, plan without them."""
    try:
        if not any(corridor.touches_pakistan(c) for c in route_coords):
            return None
    except Exception:
        return None
    return PkContext(
        pk_feeds.FeedState("PMD fog", "unavailable", "PMD fog update unavailable; fog is not included in the risk."),
        pk_feeds.FeedState(
            "NHMP advisory", "unavailable", "NHMP travel advisories unavailable; closures are not checked."
        ),
    )


def _bbox_overlaps(a, b, pad: float = 0.05) -> bool:
    return not (a[2] + pad < b[0] or b[2] + pad < a[0] or a[3] + pad < b[1] or b[3] + pad < a[1])


def _route_bbox(coords: list[LatLon]) -> tuple[float, float, float, float]:
    return (
        min(p[0] for p in coords),
        min(p[1] for p in coords),
        max(p[0] for p in coords),
        max(p[1] for p in coords),
    )


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _eta(cp: dict) -> datetime:
    return datetime.fromisoformat(cp["eta"].replace("Z", "+00:00"))


def _pk_hour(dt: datetime) -> float:
    local = dt.astimezone(UTC) + PKT
    return local.hour + local.minute / 60


def apply_to_route(
    ctx: PkContext,
    coords: list[LatLon],
    cum_mi: list[float],
    cum_s: list[float],
    cps: list[dict],
    departure: datetime,
) -> tuple[list[Risk], dict]:
    """Raise checkpoint risk where the feeds say so. Mutates ``cps`` (risk
    and a new ``road`` block) and returns the final levels plus the route's
    ``road_alerts`` / ``fog_sectors`` extras."""
    total = cum_mi[-1]
    bounds = corridor.segment_bounds([c["mile"] for c in cps], total)
    index = corridor.RouteIndex(coords, cum_mi)
    rbox = _route_bbox(coords)
    fog_at: dict[int, dict] = {}
    adv_at: dict[int, list[dict]] = {}
    fog_sectors: list[dict] = []
    alerts: list[dict] = []

    if ctx.fog.usable and ctx.fog.bulletin is not None:
        table = sector_table()
        for road in ctx.fog.bulletin.roads:
            for sf in road.sectors:
                key = pmd_fog.sector_key(sf.road, sf.sector)
                geo = table.get(key) if key else None
                if geo is None:
                    ctx.unmapped.add(f"{sf.road} {sf.sector}")
                    continue
                if not _bbox_overlaps(geo.bbox, rbox):
                    continue
                m = corridor.match_sector(index, geo.lines)
                if m is None:
                    continue
                hits = corridor.checkpoints_for_range(bounds, m.start_mi, m.end_mi)
                peak = pmd_fog.Fog.NONE
                for i in hits:
                    hour = _pk_hour(_eta(cps[i]))
                    w_i = next((k for k, w in enumerate(road.windows) if w.contains(hour)), None)
                    level = sf.levels[w_i] if w_i is not None and w_i < len(sf.levels) else None
                    if level is None:
                        continue
                    peak = max(peak, level)
                    if level == pmd_fog.Fog.NONE:
                        continue
                    cur = fog_at.get(i)
                    if cur is None or level > cur["_level"]:
                        fog_at[i] = {
                            "_level": level,
                            "level": level.label,
                            "risk": pmd_fog.fog_risk(level).key,
                            "road": geo.road,
                            "sector": geo.sector,
                            "window": road.windows[w_i].label + " PKT",
                        }
                fog_sectors.append(
                    {
                        "road": geo.road,
                        "sector": geo.sector,
                        "start_mi": round(m.start_mi, 1),
                        "end_mi": round(m.end_mi, 1),
                        "peak": peak.label,
                        "checkpoints": hits,
                    }
                )

    if ctx.nhmp.usable:
        for a in ctx.nhmp.advisories:
            eff = nhmp.effect(a)
            if eff is None or a.start is None:
                continue
            span = corridor.match_span(index, a.start, a.end)
            if span is None:
                continue
            lo, hi = span
            mid = point_at(coords, cum_mi, cum_s, (lo + hi) / 2)
            eta = departure + timedelta(seconds=mid.seconds)
            if not a.active_at(eta):
                continue
            p1 = point_at(coords, cum_mi, cum_s, max(0.0, lo - 3))
            p2 = point_at(coords, cum_mi, cum_s, min(total, hi + 3))
            if not nhmp.applies_to_direction(a.carriageway, p2.lat - p1.lat, p2.lon - p1.lon):
                continue
            hits = corridor.checkpoints_for_range(bounds, lo, hi)
            alert = {
                "id": a.id,
                "source": "NHMP",
                "kind": eff.kind,
                "level": eff.level.key,
                "warning": eff.warning,
                "label": eff.label,
                "title": a.title,
                "message": a.message,
                "road": a.road,
                "carriageway": a.carriageway or None,
                "start_mi": round(lo, 1),
                "end_mi": round(hi, 1),
                "eta": _iso(eta),
                "expires": _iso(a.expires) if a.expires else None,
                "checkpoints": hits,
            }
            alerts.append(alert)
            for i in hits:
                adv_at.setdefault(i, []).append({**alert, "_risk": eff.level})

    levels: list[Risk] = []
    for i, cp in enumerate(cps):
        base = Risk(cp["risk"]["score"])
        fog = fog_at.get(i)
        advs = adv_at.get(i, [])
        road_reasons: list[tuple[Risk, str, str]] = []
        if fog:
            r = pmd_fog.fog_risk(fog["_level"])
            road_reasons.append(
                (r, "fog", f"PMD fog: {fog['level']} on {fog['road']} {fog['sector']}, {fog['window']} ({r.label})")
            )
        for adv in advs:
            if adv["_risk"] > Risk.LOW:
                road_reasons.append((adv["_risk"], "road", f"NHMP: {adv['label']} ({adv['_risk'].label})"))
            elif adv["warning"]:
                road_reasons.append((Risk.LOW, "road", f"NHMP warning: {adv['label']} (no risk change)"))
        road_level = max((r for r, _, _ in road_reasons), default=Risk.LOW)
        final = max(base, road_level)
        risk = cp["risk"]
        if road_reasons:
            reasons = [x for x in risk["reasons"] if x != "All readings below risk thresholds" or final == Risk.LOW]
            reasons += [text for _, _, text in road_reasons]
            drivers = list(risk["drivers"]) if final == base else []
            for r, kind, _ in road_reasons:
                if r == final and final > Risk.LOW and kind not in drivers:
                    drivers.append(kind)
            risk.update(
                {
                    "level": final.key,
                    "label": final.label,
                    "score": int(final),
                    "reasons": reasons,
                    "drivers": drivers,
                    "weather_level": base.key,
                }
            )
        cp["road"] = {
            "fog": {k: v for k, v in fog.items() if not k.startswith("_")} if fog else None,
            "advisories": [
                {k: v for k, v in adv.items() if k in ("id", "kind", "level", "warning", "label", "road")}
                for adv in advs
            ],
        }
        levels.append(final)
    return levels, {"road_alerts": alerts, "fog_sectors": fog_sectors}


def feeds_payload(ctx: PkContext, routes: list[dict]) -> dict:
    fog = ctx.fog.payload()
    adv = ctx.nhmp.payload()
    fog["matched_sectors"] = sorted({f"{s['road']} {s['sector']}" for r in routes for s in r.get("fog_sectors", [])})
    fog["fog_checkpoints"] = sum(1 for r in routes for c in r["checkpoints"] if (c.get("road") or {}).get("fog"))
    if ctx.unmapped:
        fog["unmapped_sectors"] = sorted(ctx.unmapped)
    adv["on_routes"] = len({a["id"] for r in routes for a in r.get("road_alerts", [])})
    return {"region": "PK", "pmd_fog": fog, "nhmp": adv}


def feed_warnings(ctx: PkContext) -> list[str]:
    out = []
    for st in (ctx.fog, ctx.nhmp):
        if st.status in ("unavailable", "stale", "cached"):
            out.append(st.detail)
    return out

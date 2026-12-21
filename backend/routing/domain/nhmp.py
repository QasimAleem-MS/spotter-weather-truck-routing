"""NHMP (National Highways & Motorway Police) travel advisories: parsing and
the advisory-to-risk rules. Pure functions only: no I/O, no Django imports.

The public advisory page at nhmp.gov.pk/travel-advisory is rendered in the
browser from NHMP's read-only JSON API (``/api/v1/advisories``, cursor
paginated; also ``/api/v1/travel-advisory/geojson``). Each advisory carries a
category (road_works, diversion, fog, weather, traffic, ...), a road status
(open / partial / closed), the affected carriageway, start and end
coordinates, and published / expiry times in Pakistan time.

Rules (an advisory can only raise a checkpoint's risk, never lower it):

* Full closure with no diversion               -> No Travel
* Road closed, traffic diverted onto another road -> High (diversion shown)
* Fog / low visibility: < 50 m Severe, < 200 m High, otherwise Moderate
* Warnings, shown on the route and checkpoint but no risk change:
  carriageway closed with contraflow, lane closures (partial closure),
  partial diversions, road works
* Notices, shown only: shoulder-only closures, weather, congestion, tolls

Lane closures and contraflows are routine on Pakistan's motorways and do not
make the road unsafe, only slower; raising their risk would let the ranking's
average-risk rule push trucks onto much longer detours.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

from .risk import Risk

PKT = timezone(timedelta(hours=5), "PKT")


@dataclass(frozen=True)
class Advisory:
    id: str
    title: str
    message: str
    category: str
    severity: str
    road: str
    carriageway: str
    start: tuple[float, float] | None  # (lat, lon)
    end: tuple[float, float] | None
    road_status: str
    closure_type: str
    diversion: bool
    diversion_text: str
    visibility_m: float | None
    start_km: float | None
    end_km: float | None
    published: datetime | None
    expires: datetime | None
    resolved: bool

    def active_at(self, when: datetime) -> bool:
        if self.resolved or self.category == "resolved":
            return False
        if self.published is not None and when < self.published - timedelta(minutes=30):
            return False
        return not (self.expires is not None and when > self.expires)


@dataclass(frozen=True)
class Effect:
    level: Risk
    kind: str  # closure | diversion | contraflow | partial | works | fog | info
    label: str
    warning: bool = False  # shown as a warning even when it does not raise risk


_TS_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?")
_OFF_RE = re.compile(r"(?:UTC|GMT)?\s*([+-])(\d{2}):?(\d{2})\)?\s*$")


def parse_time(value) -> datetime | None:
    """Parse "Mon 2026-12-21 6:45 PM PKT (UTC+05:00)" or ISO 8601. Times
    without an offset are Pakistan time."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=PKT)).astimezone(UTC)
    except ValueError:
        pass
    m = _TS_RE.search(s)
    if not m:
        return None
    y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
    sec = int(m.group(6) or 0)
    ampm = m.group(7)
    if ampm:
        h %= 12
        if ampm.lower() == "pm":
            h += 12
    tz = PKT
    off = _OFF_RE.search(s)
    if off:
        sign = 1 if off.group(1) == "+" else -1
        tz = timezone(sign * timedelta(hours=int(off.group(2)), minutes=int(off.group(3))))
    try:
        return datetime(y, mo, d, h, mi, sec, tzinfo=tz).astimezone(UTC)
    except ValueError:
        return None


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _point(lat, lon) -> tuple[float, float] | None:
    a, b = _num(lat), _num(lon)
    if a is None or b is None or not (-90 <= a <= 90 and -180 <= b <= 180) or (a == 0 and b == 0):
        return None
    return (a, b)


def _lnglat(v) -> tuple[float, float] | None:
    if isinstance(v, list | tuple) and len(v) >= 2:
        return _point(v[1], v[0])
    return None


def _text(v) -> str:
    return " ".join(str(v).split()) if v not in (None, "") else ""


def from_record(rec: dict) -> Advisory | None:
    """One advisory from the API's ``data`` list or a GeoJSON feature's
    properties (which use snapped [lon, lat] pairs instead of start_lat...)."""
    if not isinstance(rec, dict) or rec.get("id") in (None, ""):
        return None
    start = _point(rec.get("start_lat"), rec.get("start_lng")) or _lnglat(rec.get("snapped_start"))
    end = _point(rec.get("end_lat"), rec.get("end_lng")) or _lnglat(rec.get("snapped_end"))
    if start is None and end is None:
        return None
    if start is None:
        start, end = end, None
    div = rec.get("diversion") if isinstance(rec.get("diversion"), dict) else {}
    via = " ".join(
        x
        for x in (
            f"from {div.get('from')}" if div.get("from") else "",
            f"via {div.get('via')}" if div.get("via") else "",
            f"to {div.get('to')}" if div.get("to") else "",
        )
        if x
    )
    diversion_text = _text(rec.get("alternate_route")) or via
    return Advisory(
        id=str(rec["id"]),
        title=_text(rec.get("title")) or "NHMP advisory",
        message=_text(rec.get("message")),
        category=_text(rec.get("category")).lower(),
        severity=_text(rec.get("severity")).lower(),
        road=_text(rec.get("route_name")),
        carriageway=_text(rec.get("carriageway")).lower(),
        start=start,
        end=end,
        road_status=_text(rec.get("road_status")).lower(),
        closure_type=_text(rec.get("closure_type")).lower(),
        diversion=bool(div.get("available")) or bool(_text(rec.get("alternate_route"))),
        diversion_text=diversion_text,
        visibility_m=_num(rec.get("visibility_meters")),
        start_km=_num(rec.get("start_km")),
        end_km=_num(rec.get("end_km")),
        published=parse_time(rec.get("published_at")),
        expires=parse_time(rec.get("expires_at")),
        resolved=bool(rec.get("resolved_at")),
    )


def parse_payload(payload) -> list[Advisory]:
    """Advisories from ``/api/v1/advisories`` ({"data": [...]}) or the GeoJSON
    endpoint (FeatureCollection). Unknown shapes give an empty list."""
    records: Iterable = []
    if isinstance(payload, dict):
        if isinstance(payload.get("data"), list):
            records = payload["data"]
        elif isinstance(payload.get("features"), list):
            records = [f.get("properties") for f in payload["features"] if isinstance(f, dict)]
        elif isinstance(payload.get("alerts"), list):
            records = payload["alerts"]
    elif isinstance(payload, list):
        records = payload
    out: dict[str, Advisory] = {}
    for rec in records:
        adv = from_record(rec) if isinstance(rec, dict) else None
        if adv is not None:
            out[adv.id] = adv
    return list(out.values())


def effect(a: Advisory) -> Effect | None:
    """What an advisory does to the checkpoint it sits on. ``None`` = ignore."""
    if a.resolved or a.category == "resolved":
        return None
    road = a.road or "the road"
    if a.category == "fog" or (a.visibility_m is not None and a.category in ("fog", "weather", "")):
        v = a.visibility_m
        if v is not None and v < 50:
            return Effect(Risk.SEVERE, "fog", f"Dense fog on {road}, visibility {v:.0f} m")
        if v is not None and v < 200:
            return Effect(Risk.HIGH, "fog", f"Fog on {road}, visibility {v:.0f} m")
        vis = f", visibility {v:.0f} m" if v is not None else ""
        return Effect(Risk.MODERATE, "fog", f"Fog alert on {road}{vis}")
    closed = a.road_status == "closed" or (a.closure_type == "full" and a.road_status != "partial")
    if closed:
        if not a.diversion:
            return Effect(Risk.NO_TRAVEL, "closure", f"{road} closed, no diversion given", True)
        if is_contraflow(a.diversion_text):
            via = _via(a.diversion_text)
            return Effect(Risk.LOW, "contraflow", f"{road} carriageway closed, traffic on {via}", True)
        detail = f" (diversion {a.diversion_text})" if a.diversion_text else " (diversion in place)"
        return Effect(Risk.HIGH, "diversion", f"{road} closed{detail}", True)
    if a.road_status == "partial" and a.closure_type == "shoulder":
        return Effect(Risk.LOW, "info", f"Shoulder closed on {road}, all lanes open")
    if a.road_status == "partial":
        if a.category == "diversion":
            return Effect(Risk.LOW, "diversion", f"Partial closure with diversion on {road}", True)
        return Effect(Risk.LOW, "partial", f"Partial closure on {road}", True)
    if a.category in ("road_works", "diversion") and a.road_status != "open":
        return Effect(Risk.LOW, "works", f"Road works on {road}", True)
    return Effect(Risk.LOW, "info", a.title)


_CONTRAFLOW_RE = re.compile(
    r"opposite carriageway|other carriageway|contra.?flow|lane of (?:the )?\w+bound|alongside|same (?:route|road)",
    re.I,
)


def is_contraflow(diversion_text: str) -> bool:
    """A diversion that keeps traffic on the same road (the other carriageway or
    one of its lanes): the road stays open, slower and narrower."""
    return bool(_CONTRAFLOW_RE.search(diversion_text or ""))


def _via(text: str) -> str:
    m = re.search(r"via (.+?)(?:,| rejoin|$)", text or "", re.I)
    return m.group(1).strip() if m else "the other carriageway"


def applies_to_direction(carriageway: str, dlat: float, dlon: float) -> bool:
    """Does an advisory on ``carriageway`` affect traffic moving by (dlat, dlon)?
    Unknown or ambiguous cases count as affected (the cautious reading)."""
    c = (carriageway or "").lower()
    if not c or c in ("both", "all", "both directions"):
        return True
    north_south = "north" in c or "south" in c
    east_west = "east" in c or "west" in c
    if not (north_south or east_west):
        return True
    dx = dlon * math.cos(math.radians(30))
    norm = math.hypot(dlat, dx)
    if norm == 0:
        return True
    if north_south:
        if abs(dlat) < 0.25 * norm:
            return True
        return ("north" in c) == (dlat > 0)
    if abs(dx) < 0.25 * norm:
        return True
    return ("east" in c) == (dx > 0)

"""End-to-end /api/plan for Pakistan routes with the road feeds faked from saved
fixtures, plus the guarantees for everyone else: a feed failure never breaks a
plan, and routes outside Pakistan are untouched."""

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from routing import pk_roads
from routing.domain import nhmp, pmd_fog
from routing.domain.pmd_fog import Fog
from routing.domain.pmd_fog import sector_key as skey
from routing.services import osrm, pk_feeds, weather
from routing.services.weather import HourlySeries

from .conftest import arc, osrm_route

FIX = Path(__file__).parent / "fixtures"
M2 = [
    "Islamabad - Kallar Kahar",
    "Kallar Kahar - Kot Momin",
    "Kot Momin - Pindi Bhattian",
    "Pindi Bhattian - Sheikhupura",
    "Sheikhupura - Lahore",
]


def m2_points():
    """A route that follows the M-2 sector lines from Islamabad to Lahore."""
    table = pk_roads.sector_table()
    pts = []
    for name in M2:
        for line in table[skey("M2", name)].lines:
            pts.extend(line)
    return pts


def calm_weather(points, start, end, **kw):
    out = {}
    start_epoch = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
    n = 24 * ((end - start).days + 1)
    for p in points:
        rp = weather.round_point(p)
        out[rp] = HourlySeries(start_epoch, [5.0] * n, [5.0] * n, [0.0] * n, [0.0] * n, [50.0] * n, [0] * n)
    return out


def next_pkt(hour: int) -> datetime:
    """The next time it is ``hour``:00 in Pakistan (UTC+5), at least 2 h ahead."""
    now = datetime.now(UTC)
    t = (now + timedelta(hours=5)).replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(hours=5)
    while t < now + timedelta(hours=2):
        t += timedelta(days=1)
    return t


def fixture_bulletin(issue=None, override=None):
    b = pmd_fog.merge(
        pmd_fog.parse_bulletin((FIX / "pmd_motorway.html").read_text()),
        pmd_fog.parse_bulletin((FIX / "pmd_highway.html").read_text()),
    )
    roads = []
    for r in b.roads:
        sectors = []
        for s in r.sectors:
            if override and s.road in override:
                s = dataclasses.replace(s, levels=tuple([override[s.road]] * len(s.levels)))
            sectors.append(s)
        roads.append(dataclasses.replace(r, sectors=tuple(sectors)))
    return dataclasses.replace(b, roads=tuple(roads), issue_date=issue or pk_feeds.pk_today(datetime.now(UTC)))


def ok_fog(bulletin):
    return pk_feeds.FeedState(
        "PMD fog", "ok", "PMD fog update issued today.", datetime.now(UTC), bulletin.issue_date, bulletin=bulletin
    )


def ok_nhmp(advisories):
    return pk_feeds.FeedState(
        "NHMP advisory",
        "ok",
        f"NHMP advisories: {len(advisories)} active nationwide.",
        datetime.now(UTC),
        advisories=advisories,
    )


def down(name):
    return pk_feeds.FeedState(name, "unavailable", f"{name} unavailable (HTTP 403).")


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def pk_trip(monkeypatch):
    pts = m2_points()
    route = osrm_route(pts, mph=60)
    route["via_roads"] = ["M-2"]
    monkeypatch.setattr(osrm, "fetch_routes", lambda p, alternatives: [route] if alternatives else [])
    monkeypatch.setattr(weather, "get_series", calm_weather)
    monkeypatch.setattr(weather, "resolve_timezone", lambda lat, lon: "Asia/Karachi")
    return pts


def feeds(monkeypatch, fog, adv):
    monkeypatch.setattr(pk_feeds, "get_all", lambda now=None: (fog, adv))


def plan(client, pts, departure):
    body = {
        "origin": {"name": "Islamabad", "lat": pts[0][0], "lon": pts[0][1]},
        "destination": {"name": "Lahore", "lat": pts[-1][0], "lon": pts[-1][1]},
        "departure": departure.isoformat().replace("+00:00", "Z"),
        "load_lb": 30_000,
        "interval_mi": 25,
    }
    r = client.post("/api/plan", body, format="json")
    assert r.status_code == 200, r.content
    return r.json()


def test_shallow_fog_at_eta_window_raises_to_moderate(client, pk_trip, monkeypatch):
    feeds(monkeypatch, ok_fog(fixture_bulletin()), ok_nhmp([]))
    data = plan(client, pk_trip, next_pkt(2))  # 2 AM PKT: Shallow on all M-2 sectors 2-8 AM
    route = data["routes"][0]
    assert data["road_feeds"]["pmd_fog"]["status"] == "ok"
    assert {s["road"] for s in route["fog_sectors"]} == {"M2"}
    assert len(route["fog_sectors"]) == 5
    fogged = [c for c in route["checkpoints"] if c["road"]["fog"]]
    assert fogged, "expected fog on the M-2 checkpoints"
    for c in fogged:
        assert c["road"]["fog"]["level"] == "Shallow"
        assert c["risk"]["level"] == "moderate" and c["risk"]["weather_level"] == "low"
        assert "fog" in c["risk"]["drivers"]
        assert any(x.startswith("PMD fog: Shallow on M2") for x in c["risk"]["reasons"])
        assert "All readings below risk thresholds" not in c["risk"]["reasons"]
    assert route["stats"]["miles"]["moderate"] > 0
    assert data["road_feeds"]["pmd_fog"]["fog_checkpoints"] == len(fogged)


def test_no_fog_in_the_afternoon_window(client, pk_trip, monkeypatch):
    feeds(monkeypatch, ok_fog(fixture_bulletin()), ok_nhmp([]))
    data = plan(client, pk_trip, next_pkt(12))  # 12 PM - 4 PM: all "No Fog"
    route = data["routes"][0]
    assert all(c["road"]["fog"] is None for c in route["checkpoints"])
    assert route["stats"]["max_level"] == "low"
    assert route["fog_sectors"]  # the corridor is still matched


@pytest.mark.parametrize(("fog", "level"), [(Fog.MODERATE, "high"), (Fog.DENSE, "severe")])
def test_moderate_and_dense_fog(client, pk_trip, monkeypatch, fog, level):
    feeds(monkeypatch, ok_fog(fixture_bulletin(override={"M2": fog})), ok_nhmp([]))
    data = plan(client, pk_trip, next_pkt(12))
    route = data["routes"][0]
    assert {c["risk"]["level"] for c in route["checkpoints"] if c["road"]["fog"]} == {level}
    assert route["stats"]["max_level"] == level


def test_gt_road_fog_does_not_leak_onto_the_motorway(client, pk_trip, monkeypatch):
    feeds(monkeypatch, ok_fog(fixture_bulletin(override={"N5-1": Fog.DENSE, "N5-2": Fog.DENSE})), ok_nhmp([]))
    data = plan(client, pk_trip, next_pkt(12))
    route = data["routes"][0]
    assert all(s["road"] == "M2" for s in route["fog_sectors"])
    assert route["stats"]["max_level"] == "low"


def test_stale_bulletin_is_not_applied_and_says_so(client, pk_trip, monkeypatch):
    b = fixture_bulletin(override={"M2": Fog.DENSE})
    stale = pk_feeds.FeedState(
        "PMD fog",
        "stale",
        "PMD fog update is out of date (issued 17 Dec 2026); fog is not included in the risk.",
        issued=b.issue_date,
    )
    feeds(monkeypatch, stale, ok_nhmp([]))
    data = plan(client, pk_trip, next_pkt(12))
    assert data["routes"][0]["stats"]["max_level"] == "low"
    assert data["road_feeds"]["pmd_fog"]["status"] == "stale"
    assert stale.detail in data["warnings"]


def _closure_on_route(pts, **kw):
    a, b = pts[len(pts) // 2], pts[len(pts) // 2 + 1]
    rec = {
        "id": 9001,
        "title": "Road closed on M-2",
        "category": "road_works",
        "route_name": "M-2",
        "carriageway": "both",
        "start_lat": a[0],
        "start_lng": a[1],
        "end_lat": b[0],
        "end_lng": b[1],
        "road_status": "closed",
        "closure_type": "full",
        "diversion": {"available": False},
        "published_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        "expires_at": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
    }
    rec.update(kw)
    return nhmp.from_record(rec)


def test_full_closure_makes_route_unsafe(client, pk_trip, monkeypatch):
    feeds(monkeypatch, down("PMD fog"), ok_nhmp([_closure_on_route(pk_trip)]))
    data = plan(client, pk_trip, next_pkt(12))
    route = data["routes"][0]
    assert route["stats"]["unsafe"] is True
    alert = route["road_alerts"][0]
    assert alert["kind"] == "closure" and alert["level"] == "no_travel"
    hit = route["checkpoints"][alert["checkpoints"][0]]
    assert hit["risk"]["level"] == "no_travel" and "road" in hit["risk"]["drivers"]
    assert any(r.startswith("NHMP: M-2 closed") for r in hit["risk"]["reasons"])
    assert data["road_feeds"]["nhmp"]["on_routes"] == 1
    assert "Every option crosses No Travel" in data["recommendation"]["headline"]


def test_closure_in_the_other_direction_is_ignored(client, pk_trip, monkeypatch):
    feeds(monkeypatch, down("PMD fog"), ok_nhmp([_closure_on_route(pk_trip, carriageway="northbound")]))
    data = plan(client, pk_trip, next_pkt(12))  # Islamabad -> Lahore runs south
    assert data["routes"][0]["road_alerts"] == []
    assert data["routes"][0]["stats"]["unsafe"] is False


def test_closure_expired_before_eta_is_ignored(client, pk_trip, monkeypatch):
    adv = _closure_on_route(pk_trip, expires_at=(datetime.now(UTC) + timedelta(minutes=30)).isoformat())
    feeds(monkeypatch, down("PMD fog"), ok_nhmp([adv]))
    data = plan(client, pk_trip, next_pkt(12))
    assert data["routes"][0]["road_alerts"] == []


def test_contraflow_is_a_warning_not_a_stop(client, pk_trip, monkeypatch):
    adv = _closure_on_route(
        pk_trip, diversion={"available": True, "from": "220", "via": "the opposite carriageway", "to": "218"}
    )
    feeds(monkeypatch, down("PMD fog"), ok_nhmp([adv]))
    data = plan(client, pk_trip, next_pkt(12))
    route = data["routes"][0]
    alert = route["road_alerts"][0]
    assert alert["kind"] == "contraflow" and alert["warning"] is True and alert["level"] == "low"
    assert route["stats"]["unsafe"] is False and route["stats"]["max_level"] == "low"
    cp = route["checkpoints"][alert["checkpoints"][0]]
    assert any(r.startswith("NHMP warning: M-2 carriageway closed") for r in cp["risk"]["reasons"])
    assert cp["road"]["advisories"][0]["kind"] == "contraflow"


def test_closure_diverted_to_another_road_is_high(client, pk_trip, monkeypatch):
    adv = _closure_on_route(pk_trip, diversion={"available": True, "from": "707", "via": "G.T. Road", "to": "655"})
    feeds(monkeypatch, down("PMD fog"), ok_nhmp([adv]))
    data = plan(client, pk_trip, next_pkt(12))
    route = data["routes"][0]
    assert route["road_alerts"][0]["level"] == "high"
    assert route["stats"]["high_mi"] > 0 and not route["stats"]["unsafe"]
    assert any("NHMP reports M-2 closed (diversion from 707 via G.T. Road to 655)" in w for w in data["warnings"])


def test_saved_nhmp_fixture_on_m2(client, pk_trip, monkeypatch):
    advisories = nhmp.parse_payload(json.loads((FIX / "nhmp_advisories.json").read_text()))
    # Re-time the saved advisories so they are live for this test run.
    live = [
        dataclasses.replace(
            a, published=datetime.now(UTC) - timedelta(hours=1), expires=datetime.now(UTC) + timedelta(days=2)
        )
        for a in advisories
    ]
    feeds(monkeypatch, down("PMD fog"), ok_nhmp(live))
    data = plan(client, pk_trip, next_pkt(12))
    ids = {a["id"] for a in data["routes"][0]["road_alerts"]}
    assert ids <= {"1897", "1879", "1844", "1758", "2005", "1697"}  # only M-2 advisories can match
    assert "2010" not in ids and "1374" not in ids  # N-5 in Punjab / Sindh


def test_both_feeds_down_plan_still_works(client, pk_trip, monkeypatch):
    feeds(monkeypatch, down("PMD fog"), down("NHMP advisory"))
    data = plan(client, pk_trip, next_pkt(12))
    assert data["routes"][0]["stats"]["max_level"] == "low"
    assert data["road_feeds"]["pmd_fog"]["status"] == "unavailable"
    assert data["road_feeds"]["nhmp"]["status"] == "unavailable"
    assert "PMD fog unavailable (HTTP 403)." in data["warnings"]
    assert all(c["road"] == {"fog": None, "advisories": []} for c in data["routes"][0]["checkpoints"])


def test_feed_crash_never_breaks_planning(client, pk_trip, monkeypatch):
    def boom(now=None):
        raise RuntimeError("feeds exploded")

    monkeypatch.setattr(pk_feeds, "get_all", boom)
    data = plan(client, pk_trip, next_pkt(12))
    assert data["routes"][0]["distance_mi"] > 200
    assert data["road_feeds"]["pmd_fog"]["status"] == "unavailable"


def test_overlay_crash_keeps_weather_risk(client, pk_trip, monkeypatch):
    feeds(monkeypatch, ok_fog(fixture_bulletin()), ok_nhmp([]))

    def boom(*a, **kw):
        raise RuntimeError("bad geometry")

    monkeypatch.setattr(pk_roads, "apply_to_route", boom)
    data = plan(client, pk_trip, next_pkt(2))
    assert data["routes"][0]["stats"]["max_level"] == "low"


def test_us_routes_never_touch_the_feeds(client, monkeypatch):
    routes = [osrm_route(arc((35.0, -100.0), (35.0, -95.0), b)) for b in (0.0, 1.0, -1.0)]
    monkeypatch.setattr(osrm, "fetch_routes", lambda p, alternatives: routes if alternatives else [])
    monkeypatch.setattr(weather, "get_series", calm_weather)
    monkeypatch.setattr(weather, "resolve_timezone", lambda lat, lon: "America/Chicago")

    def must_not_run(now=None):
        raise AssertionError("Pakistan feeds fetched for a US trip")

    monkeypatch.setattr(pk_feeds, "get_all", must_not_run)
    body = {
        "origin": {"name": "West", "lat": 35.0, "lon": -100.0},
        "destination": {"name": "East", "lat": 35.0, "lon": -95.0},
        "departure": (datetime.now(UTC) + timedelta(hours=6)).isoformat(),
        "load_lb": 30_000,
        "interval_mi": 25,
    }
    r = client.post("/api/plan", body, format="json")
    assert r.status_code == 200
    data = r.json()
    assert "road_feeds" not in data
    for route in data["routes"]:
        assert "road_alerts" not in route and "fog_sectors" not in route
        assert all("road" not in c and "weather_level" not in c["risk"] for c in route["checkpoints"])

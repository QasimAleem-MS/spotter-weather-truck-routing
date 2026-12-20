"""End-to-end API tests with the upstream services replaced by fakes."""

from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.test import APIClient

from routing.services import geocoding, osrm, weather
from routing.services.http import UpstreamError
from routing.services.weather import HourlySeries

from .conftest import arc, osrm_route

ORIGIN = (35.0, -100.0)
DEST = (35.0, -95.0)  # ~280 mi due east


def fake_series_factory(wind_fn):
    """Weather where wind depends on the location only; no rain or snow."""

    def get_series(points, start, end, **kw):
        out = {}
        start_epoch = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
        n = 24 * ((end - start).days + 1)
        for p in points:
            rp = weather.round_point(p)
            w = wind_fn(rp)
            out[rp] = HourlySeries(start_epoch, [w] * n, [w] * n, [0.0] * n, [0.0] * n, [40.0] * n, [0] * n)
        return out

    return get_series


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def three_routes(monkeypatch):
    routes = [
        osrm_route(arc(ORIGIN, DEST, 0.0)),  # straight, fastest
        osrm_route(arc(ORIGIN, DEST, 1.2)),  # bows north
        osrm_route(arc(ORIGIN, DEST, -1.2)),  # bows south
    ]
    monkeypatch.setattr(osrm, "fetch_routes", lambda pts, alternatives: routes if alternatives else [])
    monkeypatch.setattr(weather, "resolve_timezone", lambda lat, lon: "America/Chicago")
    return routes


def departure(hours=6):
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0).isoformat()


def body(**kw):
    b = {
        "origin": {"name": "West", "lat": ORIGIN[0], "lon": ORIGIN[1]},
        "destination": {"name": "East", "lat": DEST[0], "lon": DEST[1]},
        "departure": departure(),
        "load_lb": 42_000,
        "interval_mi": 25,
    }
    b.update(kw)
    return b


def test_plan_recommends_route_avoiding_wind(client, three_routes, monkeypatch):
    # 50 mph wind band on the straight line (lat 35.0); calm elsewhere.
    monkeypatch.setattr(
        weather,
        "get_series",
        fake_series_factory(lambda p: 50.0 if abs(p[0] - 35.0) < 0.05 and -98.5 < p[1] < -96.5 else 10.0),
    )
    r = client.post("/api/plan", body(), format="json")
    assert r.status_code == 200, r.content
    data = r.json()
    assert len(data["routes"]) == 3
    a, _b, _c = data["routes"]
    # 50 mph + 42,000 lb > 30,000 lb -> No Travel on the straight route
    assert a["stats"]["unsafe"] is True
    assert a["rank"] == 3
    assert data["recommendation"]["route_id"] in ("B", "C")
    assert "flagged unsafe" in a["verdict"]
    # every checkpoint carries an ETA, weather and a reasoned risk
    cp = a["checkpoints"][len(a["checkpoints"]) // 2]
    assert cp["risk"]["level"] == "no_travel"
    assert cp["risk"]["load_rule"] == "no_travel"
    assert cp["weather"]["wind_mph"] == 50.0
    assert cp["hours"] > 0
    # segment miles add up to the route length
    seg_total = sum(s["end_mi"] - s["start_mi"] for s in a["segments"])
    assert seg_total == pytest.approx(a["distance_mi"], abs=0.1)


def test_truck_factor_applied(client, three_routes, monkeypatch, settings):
    settings.TRUCK_SPEED_FACTOR = 1.15
    monkeypatch.setattr(weather, "get_series", fake_series_factory(lambda p: 5.0))
    data = client.post("/api/plan", body(), format="json").json()
    a = data["routes"][0]
    assert a["duration_s"] == pytest.approx(a["car_duration_s"] * 1.15, rel=1e-3)
    assert data["truck_speed_factor"] == 1.15


def test_tradeoff_note_when_slower_route_wins_on_moderate_only(client, three_routes, monkeypatch):
    # Moderate (28 mph) wind on the straight, fastest route only.
    monkeypatch.setattr(weather, "get_series", fake_series_factory(lambda p: 28.0 if abs(p[0] - 35.0) < 0.05 else 10.0))
    data = client.post("/api/plan", body(), format="json").json()
    assert data["recommendation"]["route_id"] != "A"
    assert "Route A is" in data["recommendation"]["tradeoff"]
    assert "faster" in data["recommendation"]["tradeoff"]


def test_calm_weather_fastest_wins(client, three_routes, monkeypatch):
    monkeypatch.setattr(weather, "get_series", fake_series_factory(lambda p: 5.0))
    data = client.post("/api/plan", body(), format="json").json()
    assert data["recommendation"]["route_id"] == "A"
    assert "faster" in data["routes"][1]["verdict"]
    assert data["recommendation"]["tradeoff"] is None


def test_interval_controls_checkpoint_count(client, three_routes, monkeypatch):
    monkeypatch.setattr(weather, "get_series", fake_series_factory(lambda p: 5.0))
    n10 = len(client.post("/api/plan", body(interval_mi=10), format="json").json()["routes"][0]["checkpoints"])
    n50 = len(client.post("/api/plan", body(interval_mi=50), format="json").json()["routes"][0]["checkpoints"])
    assert n10 > 2 * n50


def test_naive_departure_is_origin_local_time(client, three_routes, monkeypatch):
    monkeypatch.setattr(weather, "get_series", fake_series_factory(lambda p: 5.0))
    local = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT09:00")
    data = client.post("/api/plan", body(departure=local), format="json").json()
    assert data["timezone"] == "America/Chicago"
    assert data["departure"].endswith(":00Z")
    hour_utc = int(data["departure"][11:13])
    assert hour_utc in (15, 14)  # 09:00 CST/CDT


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"interval_mi": 30}, "interval_mi"),
        ({"load_lb": -5}, "load_lb"),
        ({"departure": "tomorrow"}, "departure"),
        ({"destination": {"lat": ORIGIN[0], "lon": ORIGIN[1]}}, "destination"),
    ],
)
def test_validation_errors(client, three_routes, override, field):
    r = client.post("/api/plan", body(**override), format="json")
    assert r.status_code == 400
    assert field in str(r.json())


def test_departure_window(client, three_routes):
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    far = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    assert client.post("/api/plan", body(departure=past), format="json").status_code == 400
    assert client.post("/api/plan", body(departure=far), format="json").status_code == 400


def test_upstream_failure_is_502(client, monkeypatch):
    def boom(*a, **k):
        raise UpstreamError("OSRM", "HTTP 503")

    monkeypatch.setattr(osrm, "fetch_routes", boom)
    monkeypatch.setattr(weather, "resolve_timezone", lambda lat, lon: "UTC")
    r = client.post("/api/plan", body(), format="json")
    assert r.status_code == 502
    assert r.json()["service"] == "OSRM"


def test_rate_limit_is_503_with_retry_after(client, monkeypatch):
    def limited(*a, **k):
        raise UpstreamError("Open-Meteo", "free-tier rate limit reached", rate_limited=True)

    monkeypatch.setattr(weather, "get_series", limited)
    payload = {"departure": departure(), "load_lb": 1, "routes": [[list(p) for p in arc(ORIGIN, DEST, 0.0, 10)]]}
    r = client.post("/api/heatmap", payload, format="json")
    assert r.status_code == 503
    assert r["Retry-After"] == "60"
    assert r.json()["rate_limited"] is True


def test_heatmap_frames(client, monkeypatch):
    monkeypatch.setattr(weather, "get_series", fake_series_factory(lambda p: 40.0))
    payload = {
        "departure": departure(),
        "load_lb": 45_000,
        "routes": [[list(p) for p in arc(ORIGIN, DEST, 0.0, 30)]],
    }
    r = client.post("/api/heatmap", payload, format="json")
    assert r.status_code == 200, r.content
    h = r.json()
    assert h["hours"] == 48 and len(h["times"]) == 49
    n = len(h["cells"])
    assert 0 < n <= 180
    assert all(len(frame) == n for frame in h["metrics"]["risk"])
    assert h["metrics"]["risk"][0][0] == 3  # 40 mph + 45,000 lb -> Severe
    assert h["bounds"]["north"] > h["bounds"]["south"]


def test_heatmap_validates_routes(client):
    r = client.post("/api/heatmap", {"departure": departure(), "load_lb": 1, "routes": []}, format="json")
    assert r.status_code == 400


def test_geocode_coordinates_passthrough(client):
    r = client.get("/api/geocode", {"q": "39.74, -104.99"})
    assert r.status_code == 200
    assert r.json()["results"][0]["lat"] == 39.74


def test_geocode_falls_back_when_photon_fails(client, monkeypatch):
    def photon(q, limit):
        raise UpstreamError("Photon", "timeout")

    fallback = [geocoding._place("Denver", "CO", "US", 39.74, -104.99, "city")]
    monkeypatch.setattr(geocoding, "_down_until", {})
    monkeypatch.setattr(geocoding, "PROVIDERS", (("photon", photon), ("open-meteo", lambda q, n: fallback)))
    r = client.get("/api/geocode", {"q": "Denver"})
    assert r.json()["results"][0]["label"] == "Denver, CO, US"


def test_geocode_requires_query(client):
    assert client.get("/api/geocode", {"q": "a"}).status_code == 400


def test_health(client):
    assert client.get("/api/health").json()["ok"] is True

"""Open-Meteo rate limits, the MET Norway fallback and their error messages.
All HTTP is mocked; nothing here touches the network."""

from datetime import UTC, date, datetime

import pytest
from rest_framework.test import APIClient

from routing.services import http, weather
from routing.services.http import UpstreamError, quota_kind
from routing.views import rate_limit_detail

START = date(2026, 12, 21)
END = date(2026, 12, 24)
DAILY_BODY = '{"error":true,"reason":"Daily API request limit exceeded. Please try again tomorrow."}'
MINUTELY_BODY = '{"error":true,"reason":"Minutely API request limit exceeded. Please try again in one minute."}'


class FakeResponse:
    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


def met_payload(temp_c=5.0, wind_ms=10.0, precip_mm=2.0, symbol="rain", gust_ms=None):
    """MET compact JSON: 3 hourly steps from 2026-12-21 06:00Z, then two 6-hourly steps."""
    steps = []
    for h in range(3):
        inst = {"air_temperature": temp_c, "wind_speed": wind_ms}
        if gust_ms is not None:
            inst["wind_speed_of_gust"] = gust_ms
        steps.append(
            {
                "time": f"2026-12-21T{6 + h:02d}:00:00Z",
                "data": {
                    "instant": {"details": inst},
                    "next_1_hours": {
                        "summary": {"symbol_code": symbol},
                        "details": {"precipitation_amount": precip_mm},
                    },
                    "next_6_hours": {"summary": {"symbol_code": symbol}, "details": {"precipitation_amount": 6.0}},
                },
            }
        )
    for t in ("2026-12-21T12:00:00Z", "2026-12-21T18:00:00Z"):
        steps.append(
            {
                "time": t,
                "data": {
                    "instant": {"details": {"air_temperature": temp_c, "wind_speed": wind_ms}},
                    "next_6_hours": {"summary": {"symbol_code": symbol}, "details": {"precipitation_amount": 6.0}},
                },
            }
        )
    return {"type": "Feature", "properties": {"timeseries": steps}}


class Router:
    """Fake requests session: answers by URL and records every call."""

    def __init__(self, open_meteo, met):
        self.open_meteo = open_meteo
        self.met = met
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, params, headers))
        if "open-meteo" in url:
            return self.open_meteo(params)
        if "met.no" in url:
            return self.met(params)
        if "timeapi" in url:
            return FakeResponse(200, {"timeZone": "Asia/Karachi"})
        raise AssertionError(url)

    def count(self, host):
        return sum(1 for c in self.calls if host in c[0])


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(http.time, "sleep", lambda s: None)


def install(monkeypatch, router):
    monkeypatch.setattr(http, "session", lambda: router)


def test_quota_kind_reads_open_meteo_reasons():
    assert quota_kind(DAILY_BODY) == "day"
    assert quota_kind(MINUTELY_BODY) == "minute"
    assert quota_kind('{"reason":"Hourly API request limit exceeded."}') == "hour"
    assert quota_kind("Too Many Requests") is None


def test_daily_429_fails_fast_and_is_not_called_per_minute(monkeypatch, no_sleep):
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(500))
    install(monkeypatch, router)
    with pytest.raises(UpstreamError) as info:
        http.get_json("Open-Meteo", "https://api.open-meteo.com/v1/forecast")
    exc = info.value
    assert exc.rate_limited and exc.limit == "day"
    assert router.count("open-meteo") == 1  # no pointless retries
    detail = rate_limit_detail(exc)
    assert "daily" in detail and "per-minute" not in detail


def test_minutely_429_message():
    exc = UpstreamError("Open-Meteo", "x", rate_limited=True, limit="minute")
    assert "per-minute" in rate_limit_detail(exc)


def test_parse_met_units_and_hour_ending_precip():
    s = weather.parse_met(met_payload(temp_c=5.0, wind_ms=10.0, precip_mm=2.54), START, END)
    assert s.source == "MET Norway"
    assert s.start_epoch == int(datetime(2026, 12, 21, tzinfo=UTC).timestamp())
    assert len(s.wind_mph) == 96
    assert s.wind_mph[6] == pytest.approx(22.37, abs=0.01)  # 10 m/s
    assert s.temp_f[6] == 41.0
    assert s.wind_mph[5] is None  # before the first MET step
    # next_1_hours at 06:00 covers 06-07, stamped at the hour ending 07:00
    assert s.rain_in[7] == pytest.approx(0.1)
    assert s.snow_in[7] == 0.0
    assert s.rain_in[6] is None
    assert s.weather_code[6] == 63
    # 6-hourly step at 12:00: instant values held 12..17, 6 mm spread as 1 mm/h over 13..18
    assert s.wind_mph[15] == pytest.approx(22.37, abs=0.01)
    assert s.rain_in[13] == pytest.approx(1 / 25.4, abs=1e-4)
    assert s.rain_in[18] == pytest.approx(1 / 25.4, abs=1e-4)
    r = s.at(datetime(2026, 12, 21, 6, 20, tzinfo=UTC))
    assert r.source == "MET Norway" and r.rain_in == pytest.approx(0.1)


def test_parse_met_snow_by_temperature_or_symbol():
    cold = weather.parse_met(met_payload(temp_c=-3.0, precip_mm=2.54, symbol="cloudy"), START, END)
    assert cold.rain_in[7] == 0.0
    assert cold.snow_in[7] == pytest.approx(1.0)  # 2.54 mm water -> ~2.54 cm snow -> 1 in
    flakes = weather.parse_met(met_payload(temp_c=1.0, precip_mm=2.54, symbol="lightsnow_day"), START, END)
    assert flakes.snow_in[7] == pytest.approx(1.0)
    assert flakes.weather_code[6] == 71


def test_parse_met_gusts_when_present():
    s = weather.parse_met(met_payload(gust_ms=20.0), START, END)
    assert s.gust_mph[6] == pytest.approx(44.74, abs=0.01)
    assert weather.parse_met(met_payload(), START, END).gust_mph[6] is None


def test_symbol_mapping():
    assert weather.met_symbol_to_wmo("clearsky_night") == 0
    assert weather.met_symbol_to_wmo("heavyrainandthunder") == 95
    assert weather.met_symbol_to_wmo("unknownthing") is None
    assert weather.met_symbol_to_wmo(None) is None


def test_get_series_falls_back_to_met_and_dedupes(monkeypatch, no_sleep, settings):
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(200, met_payload()))
    install(monkeypatch, router)
    # Five checkpoints within one 0.25 degree cell plus one far away.
    pts = [(24.96, 67.01), (25.02, 66.98), (25.04, 67.04), (24.93, 66.97), (25.1, 67.1), (31.55, 74.34)]
    out = weather.get_series(pts, START, END)
    assert len(out) == len({weather.round_point(p) for p in pts})
    assert all(s.source == "MET Norway" for s in out.values())
    assert router.count("met.no") == 2
    _url, params, headers = next(c for c in router.calls if "met.no" in c[0])
    assert headers["User-Agent"] == settings.MET_NORWAY_USER_AGENT
    assert "github.com/QasimAleem-MS/spotter-weather-truck-routing" in headers["User-Agent"]
    for key in ("lat", "lon"):
        assert len(params[key].split(".")[1]) <= 4
    # Open-Meteo is now skipped and the answers are cached: no new requests.
    assert weather.primary_blocked()
    before = len(router.calls)
    weather.get_series(pts, START, END)
    assert len(router.calls) == before


def test_get_series_prefers_open_meteo(monkeypatch, no_sleep):
    def om(params):
        n = len(params["latitude"].split(","))
        block = {
            "hourly": {
                "time": [f"2026-12-21T{h:02d}:00" for h in range(24)],
                "wind_speed_10m": [16.09344] * 24,
                "rain": [0.0] * 24,
                "showers": [0.0] * 24,
                "snowfall": [0.0] * 24,
                "temperature_2m": [10.0] * 24,
                "weather_code": [0] * 24,
            }
        }
        return FakeResponse(200, [block] * n if n > 1 else block)

    router = Router(om, lambda p: FakeResponse(200, met_payload()))
    install(monkeypatch, router)
    out = weather.get_series([(24.86, 67.01), (31.55, 74.34)], START, END)
    assert {s.source for s in out.values()} == {"Open-Meteo"}
    assert router.count("met.no") == 0


def test_both_sources_down_raises_rate_limited(monkeypatch, no_sleep):
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(503))
    install(monkeypatch, router)
    with pytest.raises(UpstreamError) as info:
        weather.get_series([(24.86, 67.01)], START, END)
    assert info.value.rate_limited and info.value.limit == "day"


def test_fallback_limit_raises_too_large(monkeypatch, no_sleep):
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(200, met_payload()))
    install(monkeypatch, router)
    pts = [(24.0 + i, 67.0) for i in range(5)]
    with pytest.raises(weather.FallbackTooLarge):
        weather.get_series(pts, START, END, fallback_limit=3)
    assert router.count("met.no") == 0


def test_timezone_falls_back_when_open_meteo_limited(monkeypatch, no_sleep):
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(200, met_payload()))
    install(monkeypatch, router)
    assert weather.resolve_timezone(24.86, 67.01) == "Asia/Karachi"


def _route():
    return [[24.86 + i * 0.67, 67.01 + i * 0.73] for i in range(11)]


def test_heatmap_uses_reduced_grid_on_fallback(monkeypatch, no_sleep, settings):
    settings.HEATMAP_FALLBACK_MAX_POINTS = 12
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(200, met_payload()))
    install(monkeypatch, router)
    from routing.heatmap import build_heatmap

    h = build_heatmap([_route()], datetime(2026, 12, 21, 6, tzinfo=UTC), 30000)
    assert h["reduced"] is True
    assert h["weather_sources"] == ["MET Norway"]
    assert 0 < len(h["cells"]) <= 12
    assert router.count("met.no") <= 12


def test_heatmap_unavailable_is_clear_and_plan_safe(monkeypatch, no_sleep):
    router = Router(lambda p: FakeResponse(429, text=DAILY_BODY), lambda p: FakeResponse(503))
    install(monkeypatch, router)
    from datetime import timedelta

    dep = (datetime.now(UTC) + timedelta(hours=6)).replace(minute=0, second=0, microsecond=0).isoformat()
    r = APIClient().post("/api/heatmap", {"departure": dep, "load_lb": 1, "routes": [_route()]}, format="json")
    assert r.status_code == 503
    body = r.json()
    assert body["heatmap_unavailable"] is True and body["rate_limited"] is True
    assert "route plan is unaffected" in body["detail"]
    assert "daily" in body["detail"] and "per-minute" not in body["detail"]

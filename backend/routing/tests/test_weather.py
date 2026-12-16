from datetime import UTC, datetime

import pytest

from routing.services.weather import _parse_series, forecast_window, round_point


def block(n=6):
    return {
        "hourly": {
            "time": [f"2026-12-17T{h:02d}:00" for h in range(n)],
            "wind_speed_10m": [16.09344 * h for h in range(n)],  # 0, 10, 20 ... mph
            "wind_gusts_10m": [None] * n,
            "rain": [2.54 * h for h in range(n)],  # 0, 0.1, 0.2 ... in
            "showers": [0.0] * n,
            "snowfall": [2.54 * h for h in range(n)],  # cm -> 0, 1, 2 ... in
            "temperature_2m": [0.0] * n,
            "weather_code": [0] * n,
        }
    }


def at(h, m=0):
    return datetime(2026, 12, 17, h, m, tzinfo=UTC)


def test_units_are_converted():
    s = _parse_series(block())
    assert s.wind_mph[1] == pytest.approx(10)
    assert s.rain_in[2] == pytest.approx(0.2)
    assert s.snow_in[3] == pytest.approx(3.0)
    assert s.temp_f[0] == 32


def test_rain_and_showers_are_summed():
    b = block()
    b["hourly"]["showers"] = [2.54] * 6
    assert _parse_series(b).rain_in[0] == pytest.approx(0.1)


def test_eta_lookup_wind_nearest_precip_hour_ending():
    s = _parse_series(block())
    r = s.at(at(2, 20))
    assert r.wind_mph == pytest.approx(20)  # nearest hour is 02:00
    assert r.rain_in == pytest.approx(0.3)  # 02:20 falls in the hour ending 03:00
    assert r.precip_time == at(3)
    r2 = s.at(at(2, 40))
    assert r2.wind_mph == pytest.approx(30)  # nearest is 03:00


def test_exact_hour_uses_that_hour():
    s = _parse_series(block())
    r = s.at(at(4))
    assert r.rain_in == pytest.approx(0.4)
    assert r.wind_mph == pytest.approx(40)


def test_out_of_window_is_none():
    s = _parse_series(block(3))
    r = s.at(at(9))
    assert r.wind_mph is None and r.rain_in is None


def test_missing_columns_tolerated():
    b = block()
    del b["hourly"]["showers"]
    s = _parse_series(b)
    assert s.rain_in[1] == pytest.approx(0.1)


def test_forecast_window_and_rounding():
    start, end = forecast_window(datetime(2026, 12, 17, 23, 30, tzinfo=UTC))
    assert (end - start).days == 3
    assert round_point((39.7392, -104.9903)) == (39.7, -105.0)


def test_heatmap_lattice_snap():
    from routing.heatmap import snap

    assert snap((39.74, -104.99)) == (39.75, -105.0)
    assert snap((39.6, -104.86)) == (39.5, -104.75)

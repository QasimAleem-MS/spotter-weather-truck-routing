import pytest

from routing.domain.risk import Risk, apply_load_rules, assess, classify_rain, classify_snow, classify_wind
from routing.domain.units import mm_to_in

L, M, H, S, N = Risk.LOW, Risk.MODERATE, Risk.HIGH, Risk.SEVERE, Risk.NO_TRAVEL


@pytest.mark.parametrize(
    ("mph", "expected"),
    [
        (0, L),
        (24.9, L),
        (24.94, L),  # 24.94 rounds to 24.9
        (24.96, M),  # rounds to 25.0
        (25, M),
        (30, M),
        (34, M),
        (34.9, M),
        (35, H),
        (44, H),
        (44.9, H),
        (45, S),
        (50, S),
        (54, S),
        (54.9, S),
        (55, N),
        (80, N),
    ],
)
def test_wind_bands(mph, expected):
    assert classify_wind(mph) == expected


@pytest.mark.parametrize(
    ("inch", "expected"),
    [
        (0, L),
        (0.099, L),
        (0.10, M),
        (0.2, M),
        (0.249, M),
        (0.25, H),  # shared edge 0.25 goes to the higher band
        (0.49, H),
        (0.50, S),  # shared edge 0.50 goes to the higher band
        (0.75, S),
        (1.00, S),  # No Travel is strictly > 1.00
        (1.001, N),
        (2.5, N),
    ],
)
def test_rain_bands(inch, expected):
    assert classify_rain(inch) == expected


@pytest.mark.parametrize(
    ("inch", "expected"),
    [
        (0, L),
        (0.49, L),
        (0.5, M),
        (0.99, M),
        (1.0, H),
        (1.99, H),
        (2.0, S),
        (2.5, S),
        (3.0, S),  # No Travel is strictly > 3.0
        (3.01, N),
    ],
)
def test_snow_bands(inch, expected):
    assert classify_snow(inch) == expected


def test_unit_conversion_noise_does_not_cross_boundaries():
    # 2.54 mm is exactly 0.10 in; float division must not leave it Low.
    assert classify_rain(mm_to_in(2.54)) == M
    assert classify_rain(mm_to_in(6.35)) == H  # 0.25 in


@pytest.mark.parametrize("value", [None, float("nan")])
def test_missing_values_are_low(value):
    assert classify_wind(value) == L
    assert classify_rain(value) == L
    assert classify_snow(value) == L


def test_negative_values_clamped():
    assert classify_rain(-0.5) == L


# --- Load rules ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("mph", "load", "expected"),
    [
        (55, 0, N),
        (60, 10_000, N),  # >=55 mph: any load
        (45, 30_001, N),
        (54.9, 45_000, N),  # 45-54 + >30k
        (45, 30_000, None),  # exactly 30,000 lb is not "> 30,000"
        (50, 20_000, None),
        (35, 40_001, S),
        (44.9, 80_000, S),  # 35-44 + >40k
        (35, 40_000, None),  # exactly 40,000 lb is not "> 40,000"
        (40, 35_000, None),
        (34.9, 80_000, None),  # below the band
    ],
)
def test_load_rules(mph, load, expected):
    override = apply_load_rules(mph, load)
    assert (override.level if override else None) == expected


def test_load_rule_raises_wind_level():
    a = assess(38, 0, 0, 42_000)  # wind alone is High
    assert a.wind_level == H
    assert a.level == S
    assert a.load_override == S
    assert "over 40,000 lb" in a.reasons[0]
    assert a.drivers == ("wind",)


def test_heavy_load_in_severe_wind_is_no_travel():
    assert assess(47, 0, 0, 42_000).level == N
    assert assess(47, 0, 0, 30_000).level == S  # wind band alone


def test_light_load_unaffected():
    a = assess(38, 0, 0, 25_000)
    assert a.level == H
    assert a.load_override is None


# --- Combination --------------------------------------------------------------


def test_checkpoint_risk_is_max_of_factors():
    a = assess(wind_mph=26, rain_in_hr=0.3, snow_in_hr=0.6, load_lb=10_000)
    assert (a.wind_level, a.rain_level, a.snow_level) == (M, H, M)
    assert a.level == H
    assert a.drivers == ("rain",)


def test_ties_list_every_driver():
    a = assess(wind_mph=36, rain_in_hr=0.3, snow_in_hr=0, load_lb=0)
    assert a.level == H
    assert set(a.drivers) == {"wind", "rain"}


def test_calm_checkpoint_reason():
    a = assess(5, 0, 0, 80_000)
    assert a.level == L
    assert a.reasons == ("All readings below risk thresholds",)
    assert a.drivers == ()


def test_incomplete_data_flagged():
    a = assess(None, 0.2, None, 10_000)
    assert a.level == M
    assert not a.data_complete
    assert any("unavailable" in r for r in a.reasons)


def test_labels():
    assert [r.label for r in Risk] == ["Low", "Moderate", "High", "Severe", "No Travel"]
    assert Risk.NO_TRAVEL.key == "no_travel"

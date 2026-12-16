"""Weather risk engine.

Pure functions only: no I/O, no Django imports. Every threshold from the
assessment spec lives in this module so the rules can be read (and tested)
in one place.

Boundary interpretation
-----------------------
The spec writes bands as ranges such as ``25-34`` (wind) or ``0.10-0.25``
(rain) where the upper value of one band equals the lower value of the next.
We resolve every overlap the same way: **a band includes its lower bound and
excludes its upper bound**, so a value that sits exactly on a shared edge is
promoted to the *higher* band (the safer reading for a driver).

* Wind (mph): <25 Low, [25, 35) Moderate, [35, 45) High, [45, 55) Severe,
  >=55 No Travel. Integer bands like "25-34" therefore also cover 34.6 mph.
* Rain (in/hr): <0.10 Low, [0.10, 0.25) Moderate, [0.25, 0.50) High,
  [0.50, 1.00] Severe, >1.00 No Travel. ``1.00`` exactly stays Severe because
  the spec says No Travel is strictly ``> 1.00``.
* Snow (in/hr): <0.5 Low, [0.5, 1.0) Moderate, [1.0, 2.0) High,
  [2.0, 3.0] Severe, >3.0 No Travel.

Inputs are rounded before classification (wind to 0.1 mph, rain and snow to
0.001 in) so float noise from unit conversion (2.54 mm -> 0.09999 in) never
moves a reading across a boundary.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import IntEnum


class Risk(IntEnum):
    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return _LABELS[self]

    @property
    def key(self) -> str:
        return self.name.lower()


_LABELS = {
    Risk.LOW: "Low",
    Risk.MODERATE: "Moderate",
    Risk.HIGH: "High",
    Risk.SEVERE: "Severe",
    Risk.NO_TRAVEL: "No Travel",
}

# Load rule thresholds (spec, page 2).
LOAD_NO_TRAVEL_WIND_ANY = 55.0  # >=55 mph: No Travel for any load
LOAD_SEVERE_WIND_BAND = (45.0, 55.0)  # 45-54 mph ...
LOAD_SEVERE_WIND_LIMIT_LB = 30_000  # ... and >30,000 lb: No Travel
LOAD_HIGH_WIND_BAND = (35.0, 45.0)  # 35-44 mph ...
LOAD_HIGH_WIND_LIMIT_LB = 40_000  # ... and >40,000 lb: Severe


def _clean(value: float | None, ndigits: int) -> float | None:
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return round(max(float(value), 0.0), ndigits)


def classify_wind(mph: float | None) -> Risk:
    w = _clean(mph, 1)
    if w is None:
        return Risk.LOW
    if w >= 55:
        return Risk.NO_TRAVEL
    if w >= 45:
        return Risk.SEVERE
    if w >= 35:
        return Risk.HIGH
    if w >= 25:
        return Risk.MODERATE
    return Risk.LOW


def classify_rain(inches_per_hr: float | None) -> Risk:
    r = _clean(inches_per_hr, 3)
    if r is None:
        return Risk.LOW
    if r > 1.00:
        return Risk.NO_TRAVEL
    if r >= 0.50:
        return Risk.SEVERE
    if r >= 0.25:
        return Risk.HIGH
    if r >= 0.10:
        return Risk.MODERATE
    return Risk.LOW


def classify_snow(inches_per_hr: float | None) -> Risk:
    s = _clean(inches_per_hr, 3)
    if s is None:
        return Risk.LOW
    if s > 3.0:
        return Risk.NO_TRAVEL
    if s >= 2.0:
        return Risk.SEVERE
    if s >= 1.0:
        return Risk.HIGH
    if s >= 0.5:
        return Risk.MODERATE
    return Risk.LOW


@dataclass(frozen=True)
class LoadOverride:
    level: Risk
    reason: str


def apply_load_rules(wind_mph: float | None, load_lb: float) -> LoadOverride | None:
    """Return the level forced by the load rules, or ``None`` if none applies.

    The result is combined with the plain wind level using ``max``, so a load
    rule can only make a checkpoint riskier, never safer.
    """
    w = _clean(wind_mph, 1)
    if w is None:
        return None
    if w >= LOAD_NO_TRAVEL_WIND_ANY:
        return LoadOverride(Risk.NO_TRAVEL, f"Wind {w:.0f} mph is at or above 55 mph: No Travel for any load")
    lo, hi = LOAD_SEVERE_WIND_BAND
    if lo <= w < hi and load_lb > LOAD_SEVERE_WIND_LIMIT_LB:
        return LoadOverride(
            Risk.NO_TRAVEL,
            f"Wind {w:.0f} mph with {load_lb:,.0f} lb (over 30,000 lb): No Travel",
        )
    lo, hi = LOAD_HIGH_WIND_BAND
    if lo <= w < hi and load_lb > LOAD_HIGH_WIND_LIMIT_LB:
        return LoadOverride(
            Risk.SEVERE,
            f"Wind {w:.0f} mph with {load_lb:,.0f} lb (over 40,000 lb): Severe",
        )
    return None


@dataclass(frozen=True)
class Assessment:
    level: Risk
    wind_level: Risk
    rain_level: Risk
    snow_level: Risk
    load_override: Risk | None
    reasons: tuple[str, ...]
    drivers: tuple[str, ...] = field(default_factory=tuple)
    data_complete: bool = True


def assess(
    wind_mph: float | None,
    rain_in_hr: float | None,
    snow_in_hr: float | None,
    load_lb: float,
) -> Assessment:
    """Checkpoint risk = max(wind incl. load rules, rain, snow)."""
    wind_level = classify_wind(wind_mph)
    rain_level = classify_rain(rain_in_hr)
    snow_level = classify_snow(snow_in_hr)
    override = apply_load_rules(wind_mph, load_lb)
    effective_wind = max(wind_level, override.level) if override else wind_level

    level = max(effective_wind, rain_level, snow_level)

    reasons: list[str] = []
    drivers: list[str] = []
    if override and override.level >= wind_level:
        reasons.append(override.reason)
    elif wind_level > Risk.LOW:
        reasons.append(f"Wind {_clean(wind_mph, 1):.0f} mph ({wind_level.label})")
    if rain_level > Risk.LOW:
        reasons.append(f"Rain {_clean(rain_in_hr, 3):.2f} in/hr ({rain_level.label})")
    if snow_level > Risk.LOW:
        reasons.append(f"Snow {_clean(snow_in_hr, 3):.2f} in/hr ({snow_level.label})")

    if level > Risk.LOW:
        if effective_wind == level:
            drivers.append("wind")
        if rain_level == level:
            drivers.append("rain")
        if snow_level == level:
            drivers.append("snow")

    complete = all(v is not None for v in (wind_mph, rain_in_hr, snow_in_hr))
    if not reasons:
        reasons.append("All readings below risk thresholds")
    if not complete:
        reasons.append("Some forecast values were unavailable and were treated as zero")

    return Assessment(
        level=level,
        wind_level=wind_level,
        rain_level=rain_level,
        snow_level=snow_level,
        load_override=override.level if override else None,
        reasons=tuple(reasons),
        drivers=tuple(drivers),
        data_complete=complete,
    )

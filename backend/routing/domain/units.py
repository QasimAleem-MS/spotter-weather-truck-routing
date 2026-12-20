"""Unit conversions. Open-Meteo is queried in its metric defaults
(km/h, mm, cm) and converted here so every conversion is explicit and tested.
"""

from __future__ import annotations

KMH_PER_MPH = 1.609344
MM_PER_INCH = 25.4
CM_PER_INCH = 2.54
METERS_PER_MILE = 1609.344


def kmh_to_mph(kmh: float | None) -> float | None:
    return None if kmh is None else round(kmh / KMH_PER_MPH, 2)


MPH_PER_MS = 2.2369363


def ms_to_mph(ms: float | None) -> float | None:
    """MET Norway wind, metres per second -> mph."""
    return None if ms is None else round(ms * MPH_PER_MS, 2)


def mm_to_in(mm: float | None) -> float | None:
    """Liquid precipitation, mm per hour -> inches per hour."""
    return None if mm is None else round(mm / MM_PER_INCH, 4)


def cm_to_in(cm: float | None) -> float | None:
    """Open-Meteo ``snowfall`` is snow depth in cm per hour (not water
    equivalent) -> inches of snow per hour."""
    return None if cm is None else round(cm / CM_PER_INCH, 4)


def c_to_f(c: float | None) -> float | None:
    return None if c is None else round(c * 9 / 5 + 32, 1)


def m_to_mi(m: float) -> float:
    return m / METERS_PER_MILE

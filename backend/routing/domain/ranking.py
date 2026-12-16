"""Mileage attribution and route ranking. Pure functions, no I/O.

Mileage attribution
-------------------
Each checkpoint represents the stretch of road nearest to it: from halfway
back to the previous checkpoint to halfway forward to the next one. The first
checkpoint starts at mile 0 and the last ends at the destination, so segment
miles always add up to the route length exactly and one bad reading is
counted for ``interval`` miles, never twice.

Ranking (spec order, No Travel handled first)
---------------------------------------------
1. Routes with any No Travel mile are flagged *unsafe* and ranked after every
   safe route (fewer No Travel miles first among unsafe routes).
2. Fewest Severe miles.
3. Fewest High miles.
4. Lowest average risk (mileage-weighted score, Low=0 ... No Travel=4).
5. Shortest truck travel time.

Miles are compared at 0.1 mi and average risk at 0.001 so float noise never
decides a ranking.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .risk import Risk


@dataclass(frozen=True)
class Segment:
    start_mi: float
    end_mi: float
    level: Risk
    checkpoint: int

    @property
    def miles(self) -> float:
        return self.end_mi - self.start_mi


def attribute_segments(checkpoint_miles: Sequence[float], levels: Sequence[Risk], total_mi: float) -> list[Segment]:
    if len(checkpoint_miles) != len(levels):
        raise ValueError("checkpoint_miles and levels must have the same length")
    n = len(checkpoint_miles)
    if n == 0:
        return []
    if n == 1:
        return [Segment(0.0, total_mi, levels[0], 0)]
    segs: list[Segment] = []
    for i in range(n):
        start = 0.0 if i == 0 else (checkpoint_miles[i - 1] + checkpoint_miles[i]) / 2
        end = total_mi if i == n - 1 else (checkpoint_miles[i] + checkpoint_miles[i + 1]) / 2
        if end > start:
            segs.append(Segment(start, end, levels[i], i))
    return segs


@dataclass(frozen=True)
class RouteStats:
    miles_by_level: dict[Risk, float]
    total_mi: float
    avg_risk: float
    duration_s: float

    @property
    def no_travel_mi(self) -> float:
        return self.miles_by_level.get(Risk.NO_TRAVEL, 0.0)

    @property
    def severe_mi(self) -> float:
        return self.miles_by_level.get(Risk.SEVERE, 0.0)

    @property
    def high_mi(self) -> float:
        return self.miles_by_level.get(Risk.HIGH, 0.0)

    @property
    def unsafe(self) -> bool:
        return round(self.no_travel_mi, 1) > 0


def route_stats(segments: Sequence[Segment], duration_s: float) -> RouteStats:
    by_level = {lvl: 0.0 for lvl in Risk}
    total = 0.0
    weighted = 0.0
    for s in segments:
        by_level[s.level] += s.miles
        total += s.miles
        weighted += s.miles * int(s.level)
    avg = weighted / total if total > 0 else 0.0
    return RouteStats(by_level, total, avg, duration_s)


def rank_key(stats: RouteStats) -> tuple:
    return (
        stats.unsafe,
        round(stats.no_travel_mi, 1),
        round(stats.severe_mi, 1),
        round(stats.high_mi, 1),
        round(stats.avg_risk, 3),
        round(stats.duration_s),
    )


def rank(stats: Sequence[RouteStats]) -> list[int]:
    """Indices of ``stats`` from best to worst (stable on full ties)."""
    return sorted(range(len(stats)), key=lambda i: rank_key(stats[i]))


CRITERIA = ("unsafe", "no_travel", "severe", "high", "avg_risk", "duration")


def deciding_criterion(better: RouteStats, worse: RouteStats) -> str | None:
    """Name of the first ranking criterion that separates two routes."""
    for name, a, b in zip(CRITERIA, rank_key(better), rank_key(worse), strict=True):
        if a != b:
            return name
    return None


def _hours(s: float) -> str:
    h, m = divmod(round(s / 60), 60)
    return f"{h}h {m:02d}m"


def explain_pair(best_name: str, best: RouteStats, other_name: str, other: RouteStats) -> str:
    """One sentence saying why ``best`` beats ``other``."""
    crit = deciding_criterion(best, other)
    if crit == "unsafe":
        return f"{other_name} crosses {other.no_travel_mi:.0f} mi of No Travel conditions, so it is flagged unsafe."
    if crit == "no_travel":
        return (
            f"Both routes hit No Travel conditions, but {best_name} has {best.no_travel_mi:.0f} mi of it "
            f"vs {other.no_travel_mi:.0f} mi on {other_name}."
        )
    if crit == "severe":
        return f"{best_name} has {best.severe_mi:.0f} Severe mi vs {other.severe_mi:.0f} on {other_name}."
    if crit == "high":
        return (
            f"Tied on Severe miles ({best.severe_mi:.0f}); {best_name} has {best.high_mi:.0f} High mi "
            f"vs {other.high_mi:.0f} on {other_name}."
        )
    if crit == "avg_risk":
        return (
            f"Tied on Severe and High miles; {best_name} has a lower average risk "
            f"({best.avg_risk:.2f} vs {other.avg_risk:.2f} on {other_name})."
        )
    if crit == "duration":
        diff = other.duration_s - best.duration_s
        return f"Weather risk is equal, and {best_name} is {_hours(diff)} faster than {other_name}."
    return f"{best_name} and {other_name} are tied on every criterion; the first listed wins."

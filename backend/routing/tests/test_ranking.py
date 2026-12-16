import pytest

from routing.domain.ranking import (
    RouteStats,
    Segment,
    attribute_segments,
    deciding_criterion,
    explain_pair,
    rank,
    route_stats,
)
from routing.domain.risk import Risk

L, M, H, S, N = Risk.LOW, Risk.MODERATE, Risk.HIGH, Risk.SEVERE, Risk.NO_TRAVEL


def stats(no_travel=0.0, severe=0.0, high=0.0, avg=0.0, hours=10.0, total=500.0) -> RouteStats:
    by = {lvl: 0.0 for lvl in Risk}
    by[N], by[S], by[H] = no_travel, severe, high
    by[L] = total - no_travel - severe - high
    return RouteStats(by, total, avg, hours * 3600)


# --- Segment attribution ------------------------------------------------------


def test_midpoint_ownership_sums_to_route_length():
    miles = [0, 25, 50, 75, 90]
    segs = attribute_segments(miles, [L, M, S, L, H], 90)
    assert sum(s.miles for s in segs) == pytest.approx(90)
    assert [(s.start_mi, s.end_mi) for s in segs] == [(0, 12.5), (12.5, 37.5), (37.5, 62.5), (62.5, 82.5), (82.5, 90)]


def test_one_severe_checkpoint_counts_one_interval():
    segs = attribute_segments([0, 25, 50, 75, 100], [L, L, S, L, L], 100)
    st = route_stats(segs, 3600)
    assert st.severe_mi == pytest.approx(25)
    assert st.avg_risk == pytest.approx(3 * 25 / 100)


def test_single_checkpoint_owns_whole_route():
    assert attribute_segments([0], [H], 12) == [Segment(0, 12, H, 0)]


def test_attribution_validates_lengths():
    with pytest.raises(ValueError):
        attribute_segments([0, 10], [L], 10)


def test_no_travel_mile_makes_route_unsafe():
    segs = attribute_segments([0, 25, 50], [L, N, L], 50)
    assert route_stats(segs, 1).unsafe


# --- Ranking ------------------------------------------------------------------


def test_fewest_severe_miles_wins_over_time():
    slow_safe = stats(severe=0, hours=14)
    fast_risky = stats(severe=25, hours=10)
    assert rank([fast_risky, slow_safe]) == [1, 0]


def test_high_miles_break_severe_tie():
    a = stats(severe=10, high=50)
    b = stats(severe=10, high=25)
    assert rank([a, b]) == [1, 0]


def test_average_risk_breaks_high_tie():
    a = stats(high=25, avg=0.6)
    b = stats(high=25, avg=0.4)
    assert rank([a, b]) == [1, 0]


def test_duration_is_last_tiebreaker():
    a = stats(hours=12)
    b = stats(hours=11)
    assert rank([a, b]) == [1, 0]


def test_no_travel_ranked_last_even_if_otherwise_better():
    unsafe = stats(no_travel=5, severe=0, high=0, hours=8)
    risky_but_legal = stats(severe=120, high=200, avg=2.5, hours=15)
    assert rank([unsafe, risky_but_legal]) == [1, 0]


def test_unsafe_routes_ordered_by_no_travel_miles():
    a = stats(no_travel=50)
    b = stats(no_travel=10, severe=100)
    c = stats(severe=200)
    assert rank([a, b, c]) == [2, 1, 0]


def test_float_noise_does_not_decide():
    a = stats(severe=25.000000001, hours=9)
    b = stats(severe=25.0, hours=10)
    assert rank([a, b]) == [0, 1]  # equal at 0.1 mi, so the faster one wins


def test_full_tie_is_stable():
    assert rank([stats(), stats(), stats()]) == [0, 1, 2]


# --- Explanations -------------------------------------------------------------


@pytest.mark.parametrize(
    ("better", "worse", "crit", "phrase"),
    [
        (stats(), stats(no_travel=10), "unsafe", "flagged unsafe"),
        (stats(no_travel=5), stats(no_travel=10), "no_travel", "Both routes hit No Travel"),
        (stats(severe=0), stats(severe=25), "severe", "0 Severe mi vs 25"),
        (stats(high=10), stats(high=40), "high", "10 High mi"),
        (stats(avg=0.2), stats(avg=0.5), "avg_risk", "lower average risk"),
        (stats(hours=10), stats(hours=11.5), "duration", "1h 30m faster"),
    ],
)
def test_explanations(better, worse, crit, phrase):
    assert deciding_criterion(better, worse) == crit
    assert phrase in explain_pair("Route A", better, "Route B", worse)


def test_explain_full_tie():
    assert deciding_criterion(stats(), stats()) is None
    assert "tied on every criterion" in explain_pair("Route A", stats(), "Route B", stats())

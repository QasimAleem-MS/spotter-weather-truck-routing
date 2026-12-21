"""Route/feed geometry matching and the Pakistan outline."""

import itertools

import pytest

from routing import pk_roads
from routing.domain import corridor
from routing.domain.geo import cumulative, haversine_mi


def index_for(points):
    cum = cumulative([haversine_mi(a, b) for a, b in itertools.pairwise(points)])
    return corridor.RouteIndex(points, cum), cum


def straight(a, b, n=50):
    return [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n + 1)]


def test_nearest_distance_and_mile():
    pts = straight((31.0, 73.0), (31.0, 74.0))  # ~59 mi due east
    idx, cum = index_for(pts)
    d, mile = idx.nearest((31.005, 73.5), 2.0)  # ~0.55 km north of the midpoint
    assert d == pytest.approx(0.553, abs=0.02)
    assert mile == pytest.approx(cum[-1] / 2, abs=0.2)
    assert idx.nearest((31.05, 73.5), 2.0) is None  # ~5.5 km away
    assert idx.nearest((40.0, 10.0), 50) is None


def test_single_point_route():
    idx = corridor.RouteIndex([(31.0, 73.0)], [0.0])
    assert idx.nearest((31.0, 73.001), 1.0)[1] == 0.0


def test_sector_on_route_matches_and_parallel_road_does_not():
    route = straight((31.0, 73.0), (32.0, 73.0), 100)
    idx, _ = index_for(route)
    on = [[(31.2, 73.003), (31.6, 73.004)]]
    parallel = [[(31.2, 73.15), (31.6, 73.15)]]  # ~14 km east
    m = corridor.match_sector(idx, on)
    assert m is not None and m.coverage == 1.0
    assert m.start_mi == pytest.approx(13.8, abs=0.5) and m.end_mi == pytest.approx(41.5, abs=0.5)
    assert corridor.match_sector(idx, parallel) is None
    assert corridor.match_sector(idx, []) is None


def test_sector_sharing_only_a_city_exit_does_not_match():
    route = straight((31.0, 73.0), (32.0, 73.0), 100)
    idx, _ = index_for(route)
    # First 30% runs along the route, then the sector turns away.
    sector = [[(31.0, 73.0), (31.3, 73.0), (31.3, 73.7)]]
    assert corridor.match_sector(idx, sector) is None


def test_match_span_needs_both_ends_on_route():
    route = straight((31.0, 73.0), (32.0, 73.0), 100)
    idx, _ = index_for(route)
    assert corridor.match_span(idx, (31.5, 73.002), (31.6, 73.002)) is not None
    assert corridor.match_span(idx, (31.5, 73.002), (31.6, 73.2)) is None
    lo, hi = corridor.match_span(idx, (31.5, 73.002), (31.5, 73.0021))  # a point advisory
    assert lo == hi
    assert corridor.match_span(idx, (31.5, 73.05), None) is None  # ~4.7 km off


def test_checkpoints_for_range():
    bounds = corridor.segment_bounds([0, 25, 50, 75, 90], 90)
    assert bounds == [(0, 12.5), (12.5, 37.5), (37.5, 62.5), (62.5, 82.5), (82.5, 90)]
    assert corridor.checkpoints_for_range(bounds, 30, 30) == [1]
    assert corridor.checkpoints_for_range(bounds, 90, 90) == [4]
    assert corridor.checkpoints_for_range(bounds, 36, 38) == [1]  # mostly in stretch 1
    assert corridor.checkpoints_for_range(bounds, 37, 38) == [1, 2]  # straddles the boundary evenly
    assert corridor.checkpoints_for_range(bounds, 10, 75) == [1, 2, 3]  # long sector, half of stretch 3
    assert corridor.checkpoints_for_range(bounds, 10, 70) == [1, 2]  # covers too little of stretches 0 and 3
    assert corridor.checkpoints_for_range(bounds, 75, 10) == [1, 2, 3]
    assert corridor.checkpoints_for_range(bounds, 200, 300) == []


@pytest.mark.parametrize(
    ("p", "inside"),
    [
        ((24.85, 67.02), True),  # Karachi
        ((31.55, 74.34), True),  # Lahore
        ((33.69, 73.06), True),  # Islamabad
        ((34.01, 71.58), True),  # Peshawar
        ((30.19, 67.0), True),  # Quetta
        ((25.05, 61.75), True),  # Jiwani
        ((35.92, 74.31), True),  # Gilgit
        ((31.63, 74.87), False),  # Amritsar
        ((28.6, 77.2), False),  # Delhi
        ((34.53, 69.17), False),  # Kabul
        ((29.5, 60.86), False),  # Zahedan
        ((32.78, -96.8), False),  # Dallas
    ],
)
def test_pakistan_outline(p, inside):
    assert corridor.in_polygon(p) is inside


def test_touches_pakistan():
    assert corridor.touches_pakistan([(28.6, 77.2), (31.63, 74.87), (31.55, 74.34)])
    assert not corridor.touches_pakistan([(32.78, -96.8), (39.74, -104.99)])
    assert not corridor.touches_pakistan([])


def test_sector_table_is_complete_and_on_land():
    table = pk_roads.sector_table()
    assert len(table) >= 30
    for geo in table.values():
        pts = [p for ln in geo.lines for p in ln]
        assert len(pts) >= 2
        assert sum(corridor.in_polygon(p) for p in pts) / len(pts) > 0.95, geo.sector


def test_m2_and_gt_road_sectors_stay_apart():
    """The M-2 and the N-5 both link Islamabad and Lahore; neither sector may be
    read as travelling the other."""
    table = pk_roads.sector_table()
    from routing.domain.pmd_fog import sector_key

    m2 = table[sector_key("M2", "Kallar Kahar - Kot Momin")]
    n5 = table[sector_key("N5-2", "Kharian - Gujranwala")]
    pts = [p for ln in m2.lines for p in ln]
    idx, _ = index_for(pts)
    assert corridor.match_sector(idx, m2.lines) is not None
    assert corridor.match_sector(idx, n5.lines) is None

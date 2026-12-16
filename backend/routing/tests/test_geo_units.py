import itertools
import math

import pytest

from routing.domain import geo
from routing.domain.units import c_to_f, cm_to_in, kmh_to_mph, m_to_mi, mm_to_in

DALLAS = (32.7767, -96.7970)
DENVER = (39.7392, -104.9903)


def test_haversine_known_distance():
    assert geo.haversine_mi(DALLAS, DENVER) == pytest.approx(663, abs=3)


def straight_line(n=101, miles=100.0, hours=2.0):
    coords = [(0.0, i * (miles / (n - 1)) / 69.172) for i in range(n)]  # along the equator
    seg = [geo.haversine_mi(a, b) for a, b in itertools.pairwise(coords)]
    cum_mi = geo.cumulative(seg)
    cum_s = [m / cum_mi[-1] * hours * 3600 for m in cum_mi]
    return coords, cum_mi, cum_s


def test_sample_every_includes_origin_and_destination():
    coords, cum_mi, cum_s = straight_line()
    pts = geo.sample_every(coords, cum_mi, cum_s, 25)
    assert [round(p.mile) for p in pts] == [0, 25, 50, 75, round(cum_mi[-1])]
    assert pts[0].seconds == 0
    assert pts[-1].seconds == pytest.approx(7200)


def test_short_final_stub_is_merged():
    coords, cum_mi, cum_s = straight_line(miles=103)
    miles = [round(p.mile) for p in geo.sample_every(coords, cum_mi, cum_s, 25)]
    assert miles == [0, 25, 50, 75, 103]  # no extra checkpoint at mile 100


def test_eta_interpolates_with_distance():
    coords, cum_mi, cum_s = straight_line()
    p = geo.point_at(coords, cum_mi, cum_s, 50)
    assert p.seconds == pytest.approx(50 / cum_mi[-1] * 7200)


def test_sample_every_rejects_bad_interval():
    coords, cum_mi, cum_s = straight_line()
    with pytest.raises(ValueError):
        geo.sample_every(coords, cum_mi, cum_s, 0)


def test_simplify_keeps_endpoints_and_corners():
    line = [(0, 0), (0, 1), (0, 2), (1, 2), (2, 2)]
    kept = geo.simplify(line, 0.01)
    assert kept == [0, 2, 4]


def test_offset_waypoint_is_perpendicular_and_scaled():
    o, d = (0.0, 0.0), (0.0, 10.0)  # due east
    wp = geo.offset_waypoint(o, d, 0.2)
    assert wp[1] == pytest.approx(5.0)
    assert wp[0] == pytest.approx(2.0)  # pushed north (left of travel) by 20% of length
    assert geo.offset_waypoint(o, d, -0.2)[0] == pytest.approx(-2.0)


def test_overlap_ratio():
    a = [(0.0, x / 10) for x in range(100)]
    b = [(0.0, x / 10) for x in range(50)] + [(1.0, x / 10) for x in range(50, 100)]
    assert geo.overlap_ratio(a, a) == pytest.approx(1.0)
    assert 0.4 < geo.overlap_ratio(a, b) < 0.6


def test_mercator_round_trip():
    x, y = geo.to_mercator(39.7, -105)
    lat, lon = geo.from_mercator(x, y)
    assert lat == pytest.approx(39.7)
    assert lon == pytest.approx(-105)


def test_densify_spacing():
    pts = geo.densify([(0.0, 0.0), (0.0, 1.0)], 10)
    assert len(pts) == 7  # 69 mi / 10 -> 6 pieces + end
    assert geo.min_distance_mi((0.0, 0.5), pts) < 6


def test_units():
    assert kmh_to_mph(88.5139) == pytest.approx(55, abs=0.01)
    assert mm_to_in(25.4) == 1
    assert cm_to_in(2.54) == 1  # Open-Meteo snowfall is cm of snow
    assert c_to_f(0) == 32
    assert m_to_mi(1609.344) == 1
    assert kmh_to_mph(None) is None and mm_to_in(None) is None and cm_to_in(None) is None
    assert not math.isnan(mm_to_in(0))

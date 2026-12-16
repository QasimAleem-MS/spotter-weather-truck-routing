import itertools
import math
import os
import tempfile

import pytest

os.environ.setdefault("CACHE_DIR", tempfile.mkdtemp(prefix="stormline-test-cache-"))


@pytest.fixture(autouse=True)
def _clear_cache():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


def osrm_route(points, mph=60.0):
    """Build an OSRM-shaped route dict following ``points`` (lat, lon)."""
    from routing.domain.geo import haversine_mi

    coords = [[lon, lat] for lat, lon in points]
    dist_m, dur_s = [], []
    for a, b in itertools.pairwise(points):
        mi = haversine_mi(a, b)
        dist_m.append(mi * 1609.344)
        dur_s.append(mi / mph * 3600)
    return {
        "geometry": {"type": "LineString", "coordinates": coords},
        "distance": sum(dist_m),
        "duration": sum(dur_s),
        "legs": [{"annotation": {"distance": dist_m, "duration": dur_s}, "steps": [], "summary": ""}],
        "via_roads": ["I 99"],
    }


def arc(origin, dest, bulge, n=60):
    """Points from origin to dest bowed sideways by ``bulge`` degrees."""
    out = []
    for i in range(n + 1):
        t = i / n
        lat = origin[0] + (dest[0] - origin[0]) * t + bulge * math.sin(math.pi * t)
        lon = origin[1] + (dest[1] - origin[1]) * t
        out.append((lat, lon))
    return out

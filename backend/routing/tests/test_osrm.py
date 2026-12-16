from routing.planner import distinct_via_labels
from routing.services import osrm

from .conftest import arc, osrm_route

ORIGIN, DEST = (35.0, -100.0), (35.0, -95.0)


def test_native_alternatives_used_first(monkeypatch):
    routes = [osrm_route(arc(ORIGIN, DEST, b)) for b in (0.0, 1.0, -1.0)]
    monkeypatch.setattr(osrm, "fetch_routes", lambda pts, alternatives: routes if alternatives else [])
    out = osrm.get_route_options(ORIGIN, DEST)
    assert [r.source for r in out] == ["osrm"] * 3


def test_via_waypoints_fill_missing_alternatives(monkeypatch):
    calls = []

    def fake(pts, alternatives):
        calls.append(len(pts))
        if alternatives:
            return [osrm_route(arc(ORIGIN, DEST, 0.0))]
        wp = pts[1]
        return [osrm_route(arc(ORIGIN, DEST, (wp[0] - 35.0) * 0.9))]

    monkeypatch.setattr(osrm, "fetch_routes", fake)
    out = osrm.get_route_options(ORIGIN, DEST)
    assert len(out) == 3
    assert out[0].source == "osrm"
    assert {r.source for r in out[1:]} == {"osrm-via"}
    assert 3 in calls  # origin, waypoint, destination


def test_duplicates_and_long_detours_rejected(monkeypatch):
    base = osrm_route(arc(ORIGIN, DEST, 0.0))

    def fake(pts, alternatives):
        if alternatives:
            return [base, base]  # duplicate native alternative
        wp = pts[1]
        if abs(wp[0] - 35.0) > 1.0:
            return [osrm_route(arc(ORIGIN, DEST, 6.0))]  # huge detour
        return [base]  # identical to the first route

    monkeypatch.setattr(osrm, "fetch_routes", fake)
    out = osrm.get_route_options(ORIGIN, DEST)
    assert len(out) == 1


def test_parse_falls_back_when_annotations_misaligned():
    r = osrm_route(arc(ORIGIN, DEST, 0.0, 10))
    r["legs"][0]["annotation"]["distance"] = r["legs"][0]["annotation"]["distance"][:-1]
    parsed = osrm._parse(r, "osrm")
    assert len(parsed.seg_m) == len(parsed.coords) - 1
    assert sum(parsed.seg_m) == r["distance"]


def test_distinct_via_labels():
    labels = distinct_via_labels([["I 25", "US 287"], ["I 35", "I 70", "US 50"], ["I 35", "I 70", "US 24"]])
    assert labels[0] == "I 25 · US 287"
    assert labels[1] != labels[2]
    assert labels[1].startswith("I 35")

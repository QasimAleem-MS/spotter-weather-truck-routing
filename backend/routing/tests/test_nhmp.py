"""NHMP advisory parsing and advisory-to-risk rules, against a saved API response."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from routing.domain import nhmp
from routing.domain.risk import Risk

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def advisories():
    return {a.id: a for a in nhmp.parse_payload(json.loads((FIX / "nhmp_advisories.json").read_text()))}


def rec(**kw):
    base = {
        "id": 1,
        "title": "Test",
        "category": "road_works",
        "route_name": "M-2",
        "carriageway": "both",
        "start_lat": 32.0,
        "start_lng": 73.0,
        "end_lat": 32.01,
        "end_lng": 73.01,
        "road_status": "partial",
        "closure_type": "lane_1",
        "diversion": {"available": False, "from": None, "via": None, "to": None},
        "published_at": "2026-12-21T05:00:00.000000Z",
        "expires_at": "2026-12-22T05:00:00.000000Z",
        "resolved_at": None,
    }
    base.update(kw)
    return nhmp.from_record(base)


def test_fixture_parses_fields(advisories):
    assert len(advisories) == 10
    a = advisories["1897"]
    assert a.road == "M-2" and a.carriageway == "southbound"
    assert a.start == pytest.approx((32.6350929, 72.771115))
    assert a.road_status == "closed" and a.closure_type == "full"
    assert a.diversion and "opposite carriageway" in a.diversion_text
    assert a.published == datetime(2026, 12, 19, 6, 20, tzinfo=UTC)
    assert a.expires == datetime(2026, 12, 26, 6, 20, tzinfo=UTC)
    assert a.start_km == 220 and a.end_km == 218


def test_fixture_effects(advisories):
    eff = {k: nhmp.effect(a) for k, a in advisories.items()}
    # carriageway closed, traffic on the opposite carriageway: a warning, no risk change
    assert eff["1897"].kind == "contraflow" and eff["1897"].level == Risk.LOW and eff["1897"].warning
    assert eff["1844"].kind == "contraflow"  # "3rd lane of southbound"
    # protest closure, traffic sent onto G.T. Road: strongly flagged
    assert eff["2010"].kind == "diversion" and eff["2010"].level == Risk.HIGH
    assert "G.T. Road" in eff["2010"].label
    assert eff["2005"].kind == "partial" and eff["2005"].level == Risk.LOW and eff["2005"].warning
    assert eff["1758"].kind == "info" and not eff["1758"].warning  # shoulder only, all lanes open
    assert eff["2012"].kind == "info" and eff["2012"].level == Risk.LOW  # light rain, road open
    assert eff["1881"].kind == "info"  # slow traffic, road open


def test_full_closure_without_diversion_is_no_travel():
    a = rec(road_status="closed", closure_type="full")
    e = nhmp.effect(a)
    assert e.level == Risk.NO_TRAVEL and e.kind == "closure" and e.warning
    # closure_type full with no road_status still counts as closed
    assert nhmp.effect(rec(road_status=None, closure_type="full")).level == Risk.NO_TRAVEL


def test_closure_with_alternate_route_text_only():
    a = rec(road_status="closed", closure_type="full", diversion=None, alternate_route="Use N-5 via Gujranwala")
    e = nhmp.effect(a)
    assert e.kind == "diversion" and e.level == Risk.HIGH


@pytest.mark.parametrize(
    ("vis", "level"),
    [
        (30, Risk.SEVERE),
        (49.9, Risk.SEVERE),
        (50, Risk.HIGH),
        (150, Risk.HIGH),
        (200, Risk.MODERATE),
        (None, Risk.MODERATE),
    ],
)
def test_fog_advisory_by_visibility(vis, level):
    e = nhmp.effect(rec(category="fog", road_status="open", visibility_meters=vis))
    assert e.kind == "fog" and e.level == level


def test_road_works_with_unknown_status_is_a_warning():
    e = nhmp.effect(rec(road_status=None, closure_type=None))
    assert e.kind == "works" and e.level == Risk.LOW and e.warning
    e = nhmp.effect(rec(category="diversion", road_status="partial", closure_type="multiple_lanes"))
    assert e.kind == "diversion" and e.level == Risk.LOW and e.warning


def test_resolved_is_ignored():
    assert nhmp.effect(rec(resolved_at="2026-12-21T06:00:00Z")) is None
    assert nhmp.effect(rec(category="resolved")) is None


def test_active_window():
    a = rec()
    assert a.active_at(datetime(2026, 12, 21, 12, tzinfo=UTC))
    assert not a.active_at(datetime(2026, 12, 22, 6, tzinfo=UTC))  # after expiry
    assert not a.active_at(datetime(2026, 12, 21, 3, tzinfo=UTC))  # well before publication
    assert rec(expires_at=None).active_at(datetime(2030, 1, 1, tzinfo=UTC))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-21T12:45:02.000000Z", datetime(2026, 12, 21, 12, 45, 2, tzinfo=UTC)),
        ("Mon 2026-12-21 6:45 PM PKT (UTC+05:00)", datetime(2026, 12, 21, 13, 45, tzinfo=UTC)),
        ("2026-12-21 12:05 AM", datetime(2026, 12, 20, 19, 5, tzinfo=UTC)),  # PKT by default
        ("2026-12-21 09:30", datetime(2026, 12, 21, 4, 30, tzinfo=UTC)),
        ("2026-12-21T18:00:00+05:00", datetime(2026, 12, 21, 13, tzinfo=UTC)),
        ("", None),
        (None, None),
        ("soon", None),
        (12345, None),
    ],
)
def test_parse_time(value, expected):
    assert nhmp.parse_time(value) == expected


def test_records_without_coordinates_or_id_are_dropped():
    assert rec(start_lat=None, start_lng=None, end_lat=None, end_lng=None) is None
    assert rec(id=None) is None
    assert rec(start_lat=0, start_lng=0, end_lat=None, end_lng=None) is None
    only_end = rec(start_lat=None, start_lng=None)
    assert only_end.start == (32.01, 73.01) and only_end.end is None
    assert rec(start_lat="nan", start_lng=73).start == (32.01, 73.01)


def test_geojson_payload_uses_snapped_points():
    data = json.loads((FIX / "nhmp_geojson.json").read_text())
    got = {a.id: a for a in nhmp.parse_payload(data)}
    assert set(got) == {"123", "2005", "1897"}  # the span LineString has no id and is skipped
    assert got["2005"].start == pytest.approx((31.859668, 73.711358))
    assert got["123"].end is not None


@pytest.mark.parametrize("payload", [None, "x", 5, {}, {"data": "nope"}, {"data": [1, "a", None, {}]}, []])
def test_unexpected_payloads_give_nothing(payload):
    assert nhmp.parse_payload(payload) == []


def test_duplicate_ids_are_merged():
    data = {"data": [{"id": 7, "start_lat": 31, "start_lng": 74}, {"id": 7, "start_lat": 31, "start_lng": 74}]}
    assert len(nhmp.parse_payload(data)) == 1


@pytest.mark.parametrize(
    ("carriageway", "dlat", "dlon", "applies"),
    [
        ("both", 1, 0, True),
        ("", -1, 0, True),
        ("northbound", 1, 0.2, True),
        ("northbound", -1, 0.2, False),
        ("southbound", -1, 0.5, True),
        ("southbound", 1, 0, False),
        ("southbound", 0.05, 1, True),  # heading east: ambiguous, so assume affected
        ("eastbound", 0, 1, True),
        ("westbound", 0, 1, False),
        ("northbound", 0, 0, True),
        ("towards Lahore", 1, 0, True),  # unknown label
    ],
)
def test_direction(carriageway, dlat, dlon, applies):
    assert nhmp.applies_to_direction(carriageway, dlat, dlon) is applies


@pytest.mark.parametrize(
    ("text", "contra"),
    [
        ("From 220 via the opposite carriageway, rejoin at 218", True),
        ("From 47 NB Sheikhupura via 3rd lane of southbound, rejoin at 52", True),
        ("From 54 via Paved diversion alongside Northbound carriageway", True),
        ("From 583 via same Route, rejoin at 1 KM ahead", True),
        ("From 707 SB Zahir Peer via G.T. Road, rejoin at 655", False),
        ("", False),
    ],
)
def test_contraflow_detection(text, contra):
    assert nhmp.is_contraflow(text) is contra


def test_shoulder_only_closure_is_a_notice():
    e = nhmp.effect(rec(road_status="partial", closure_type="shoulder"))
    assert e.level == Risk.LOW and e.kind == "info" and not e.warning
    lane = nhmp.effect(rec(road_status="partial", closure_type="lane_1"))
    assert lane.kind == "partial" and lane.warning

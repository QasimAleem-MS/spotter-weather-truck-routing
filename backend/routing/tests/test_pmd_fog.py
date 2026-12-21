"""PMD fog bulletin parser and fog-to-risk rules, against saved pages."""

from datetime import date
from pathlib import Path

import pytest

from routing.domain import pmd_fog
from routing.domain.pmd_fog import Fog
from routing.domain.risk import Risk

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def motorway():
    return pmd_fog.parse_bulletin((FIX / "pmd_motorway.html").read_text())


@pytest.fixture(scope="module")
def highway():
    return pmd_fog.parse_bulletin((FIX / "pmd_highway.html").read_text())


def _road(b, code):
    return next(r for r in b.roads if r.road == code)


def test_motorway_page_parses_every_road(motorway):
    assert motorway.issue_date == date(2026, 12, 17)
    assert [r.road for r in motorway.roads] == ["M1", "M2", "M3", "M4", "M5", "M9", "M11", "M14"]
    assert motorway.sector_count == 16
    m2 = _road(motorway, "M2")
    assert [w.label for w in m2.windows][:2] == ["5 PM - 8 PM", "8 PM - 11 PM"]
    assert len(m2.windows) == 8
    assert next(s.sector for s in m2.sectors) == "Islamabad - Kallar Kahar"
    assert m2.sectors[0].levels == (
        Fog.NONE,
        Fog.NONE,
        Fog.NONE,
        Fog.SHALLOW,
        Fog.SHALLOW,
        Fog.NONE,
        Fog.NONE,
        Fog.NONE,
    )


def test_lower_case_moderate_is_read(motorway):
    m1 = _road(motorway, "M1")
    assert m1.sectors[0].sector == "Peshawar - Sawabi"
    assert m1.sectors[0].levels[4] == Fog.MODERATE  # "moderate" in the 5-8 AM column


def test_highway_page_road_codes(highway):
    assert [r.road for r in highway.roads] == ["N5-1", "N5-2", "N5-3", "N5-5", "N10"]
    assert _road(highway, "N5-2").sectors[1].sector == "Gujranwala to Lahore"


def test_merge_keeps_newest_issue_date(motorway, highway):
    older = pmd_fog.FogBulletin(date(2026, 12, 15), highway.roads)
    merged = pmd_fog.merge(motorway, older, None)
    assert merged.issue_date == date(2026, 12, 17)
    assert merged.sector_count == motorway.sector_count + highway.sector_count
    assert pmd_fog.merge(None, pmd_fog.FogBulletin(None)) is None


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("No Fog", Fog.NONE),
        ("no fog ", Fog.NONE),
        ("NOFOG", Fog.NONE),
        ("Shallow", Fog.SHALLOW),
        ("shallow fog", Fog.SHALLOW),
        ("moderate", Fog.MODERATE),
        ("MODERATE", Fog.MODERATE),
        ("Dense", Fog.DENSE),
        ("Very Dense", Fog.DENSE),
        ("thick fog", Fog.DENSE),
        ("", None),
        (None, None),
        ("n/a", None),
        ("?", None),
    ],
)
def test_normalize_fog(text, level):
    assert pmd_fog.normalize_fog(text) == level


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("5 PM - 8 PM", 17, 20),
        ("11 PM - 2 AM", 23, 2),
        ("11 AM - 2 PM", 11, 14),
        ("12 AM - 3 AM", 0, 3),
        ("2 p.m. to 5 p.m.", 14, 17),
        ("05:00 AM – 08:00 AM", 5, 8),
    ],
)
def test_parse_window(text, start, end):
    w = pmd_fog.parse_window(text)
    assert (w.start_h, w.end_h) == (start, end)


def test_window_contains_wraps_midnight():
    w = pmd_fog.parse_window("11 PM - 2 AM")
    assert w.contains(23.5) and w.contains(0.0) and w.contains(1.99)
    assert not w.contains(2.0) and not w.contains(22.9)
    assert pmd_fog.parse_window("Sector") is None
    assert pmd_fog.parse_window("5 PM - 5 PM") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Issue Date: 17 December 2026", date(2026, 12, 17)),
        ("ISSUE DATE : 3rd Jan, 2027", date(2027, 1, 3)),
        ("Issue Date: December 17, 2026", date(2026, 12, 17)),
        ("Issue date 2026-12-17", date(2026, 12, 17)),
        ("Issue Date: 17-12-2026", date(2026, 12, 17)),
        ("Issue Date: 31 February 2026", None),
        ("Issued yesterday", None),
        ("", None),
    ],
)
def test_parse_issue_date(text, expected):
    assert pmd_fog.parse_issue_date(text) == expected


def test_fog_risk_mapping():
    assert pmd_fog.fog_risk(Fog.NONE) == Risk.LOW
    assert pmd_fog.fog_risk(Fog.SHALLOW) == Risk.MODERATE
    assert pmd_fog.fog_risk(Fog.MODERATE) == Risk.HIGH
    assert pmd_fog.fog_risk(Fog.DENSE) == Risk.SEVERE


def test_staleness():
    today = date(2026, 12, 21)
    assert not pmd_fog.is_stale(date(2026, 12, 21), today, 2)
    assert not pmd_fog.is_stale(date(2026, 12, 19), today, 2)
    assert pmd_fog.is_stale(date(2026, 12, 18), today, 2)
    assert pmd_fog.is_stale(date(2026, 12, 17), today, 2)
    assert pmd_fog.is_stale(None, today, 2)  # no readable date
    assert pmd_fog.is_stale(date(2027, 1, 5), today, 2)  # implausible future date


def test_cloudflare_block_page_has_no_roads():
    html = (
        "<html><head><title>Attention Required! | Cloudflare</title></head>"
        "<body><h1>Sorry, you have been blocked</h1></body></html>"
    )
    b = pmd_fog.parse_bulletin(html)
    assert b.roads == () and b.issue_date is None


@pytest.mark.parametrize("html", ["", "<html", "<table><tr><td>M2</td></tr>", "\x00\x01 garbage <<<>>>"])
def test_garbage_never_raises(html):
    assert pmd_fog.parse_bulletin(html).roads == ()


def test_markup_variants_th_headers_unclosed_cells_and_case():
    html = """
    <p>Issue Date: 20 December 2026</p>
    <h3>M-2 Islamabad - Lahore</h3>
    <table>
      <tr><th>SECTOR</th><th>5 PM-8 PM</th><th>8 PM-11 PM</th><th>11 PM-2 AM</th><th>2 AM-5 AM</th></tr>
      <tr><th>Islamabad-Kallar Kahar</th><td>DENSE<td>no fog<td>Shallow<td></tr>
      <tr><td></td><td>Dense</td></tr>
      <tr><td>Totals</td><td>-</td><td>?</td></tr>
    </table>
    <div><b>M9</b> Hyderabad - Karachi</div>
    <table><tr><td>Sector</td><td>5 PM - 8 PM</td><td>8 PM - 11 PM</td><td>11 PM - 2 AM</td></tr>
    <tr><td>Hyderabad - Karachi</td><td>No Fog</td><td>No Fog</td><td>moderate</td></tr></table>
    <table><tr><td>an unrelated table</td></tr></table>
    """
    b = pmd_fog.parse_bulletin(html)
    assert b.issue_date == date(2026, 12, 20)
    assert [r.road for r in b.roads] == ["M2", "M9"]
    m2 = b.roads[0]
    assert m2.sectors[0].levels == (Fog.DENSE, Fog.NONE, Fog.SHALLOW, None)
    # "Totals" row has one readable value ("-" = no fog), so it is kept as a row
    # but will never match a mapped sector.
    assert [s.sector for s in m2.sectors] == ["Islamabad-Kallar Kahar", "Totals"]
    assert b.roads[1].sectors[0].levels[2] == Fog.MODERATE


def test_table_without_a_road_heading_is_skipped():
    html = (
        "<table><tr><td>Sector</td><td>5 PM - 8 PM</td><td>8 PM - 11 PM</td><td>11 PM - 2 AM</td>"
        "</tr><tr><td>A - B</td><td>Dense</td><td>Dense</td><td>Dense</td></tr></table>"
    )
    assert pmd_fog.parse_bulletin(html).roads == ()


def test_road_code():
    assert pmd_fog.road_code("M2 Islamabad - Lahore") == "M2"
    assert pmd_fog.road_code("N5-1 Islamabad - Kharian") == "N5-1"
    assert pmd_fog.road_code("N10-Gawadar Jiwani-Gwadar") == "N10"
    assert pmd_fog.road_code("M-14 Fateh Jang") == "M14"
    assert pmd_fog.road_code("5 PM - 8 PM") is None
    assert pmd_fog.road_family("N5-1") == "N5"


@pytest.mark.parametrize(
    ("road", "sector", "key"),
    [
        ("M2", "Pindi Bhattian - Sheikhu Pura", ("M2", {"pindibhattian", "sheikhupura"})),
        ("M1", "Peshawar - Sawabi", ("M1", {"peshawar", "swabi"})),
        ("N5-3", "Miachannu to Multan", ("N5", {"mianchannu", "multan"})),
        ("N5-4", "Bahawalpur- R.Y.Khan", ("N5", {"bahawalpur", "rahimyarkhan"})),
        ("M14", "Mianwali - D I Khan", ("M14", {"mianwali", "dikhan"})),
        ("N6-5", "Jaccobabad - Rohri", ("N6", {"jacobabad", "rohri"})),
        ("M2", "Lahore - Islamabad", ("M2", {"islamabad", "lahore"})),
    ],
)
def test_sector_key_normalises_spelling_and_order(road, sector, key):
    assert pmd_fog.sector_key(road, sector) == (key[0], frozenset(key[1]))


def test_sector_key_rejects_odd_names():
    assert pmd_fog.sector_key("M2", "Lahore") is None
    assert pmd_fog.sector_key("M2", "A - B - C") is None


def test_every_fixture_sector_has_coordinates(motorway, highway):
    from routing import pk_roads

    table = pk_roads.sector_table()
    for b in (motorway, highway):
        for road in b.roads:
            for s in road.sectors:
                assert pmd_fog.sector_key(s.road, s.sector) in table, f"{s.road} {s.sector}"


# --- Relay (Markdown / text) form ------------------------------------------------
# pmd_*_relay.md: the HTML fixtures as a reader relay returns them (GFM tables
# under "#### M2 ..." headings, with the relay's Title/URL Source header).
# pmd_motorway_reader.txt: the live 17 Dec 2026 motorway page as fetched by a
# text reader on 21 Dec 2026 (loose pipe rows, ** emphasis left in).
# pmd_relay_cloudflare.md: the relay's real answer when PMD's firewall refuses it.

_FIX = Path(__file__).parent / "fixtures"


def _fx(name):
    return (_FIX / name).read_text()


@pytest.mark.parametrize("page", ["motorway", "highway"])
def test_relay_markdown_matches_html(page):
    html = pmd_fog.parse_bulletin(_fx(f"pmd_{page}.html"))
    md = pmd_fog.parse_any(_fx(f"pmd_{page}_relay.md"))
    assert md.roads and md == html


def test_relay_markdown_reads_m2_sectors():
    b = pmd_fog.parse_bulletin_text(_fx("pmd_motorway_relay.md"))
    assert b.issue_date.isoformat() == "2026-12-17"
    m2 = next(r for r in b.roads if r.road == "M2")
    assert m2.sectors[0].sector == "Islamabad - Kallar Kahar"
    assert len(m2.windows) == 8 and m2.windows[3].label == "2 AM - 5 AM"
    assert m2.sectors[0].levels[3] == pmd_fog.Fog.SHALLOW


def test_relay_highway_n5_sections():
    b = pmd_fog.parse_any(_fx("pmd_highway_relay.md"))
    assert {r.road for r in b.roads} >= {"N5-1", "N5-5"}


def test_loose_reader_text():
    b = pmd_fog.parse_any(_fx("pmd_motorway_reader.txt"))
    assert b.issue_date.isoformat() == "2026-12-17"
    assert b.sector_count == 16
    m1 = next(r for r in b.roads if r.road == "M1")
    assert m1.sectors[0].sector == "Peshawar - Sawabi"
    assert m1.sectors[0].levels[4] == pmd_fog.Fog.MODERATE  # lower-case "moderate"


def test_relay_cloudflare_answer_has_no_tables():
    b = pmd_fog.parse_any(_fx("pmd_relay_cloudflare.md"))
    assert b.roads == () and b.issue_date is None


def test_markdown_table_without_road_name_is_skipped():
    md = "| Sector | 5 PM - 8 PM | 8 PM - 11 PM | 11 PM - 2 AM |\n|---|---|---|---|\n| A - B | Dense | Dense | Dense |"
    assert pmd_fog.parse_bulletin_text(md).roads == ()


def test_markdown_garbage_never_raises():
    for junk in ["", "|||", "| | |\n|---|", "#### M2\n| x |", None]:
        assert pmd_fog.parse_any(junk).roads == ()

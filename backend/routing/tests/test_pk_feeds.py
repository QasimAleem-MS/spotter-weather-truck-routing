"""Feed fetching: caching, last-good fallback, staleness and every failure path.
No network: ``get_text`` is replaced by fakes."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from routing.services import pk_feeds
from routing.services.http import UpstreamError

FIX = Path(__file__).parent / "fixtures"
MOTORWAY = (FIX / "pmd_motorway.html").read_text()
HIGHWAY = (FIX / "pmd_highway.html").read_text()
ADVISORIES = (FIX / "nhmp_advisories.json").read_text()
NOW = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)  # day after the fixture's issue date
CLOUDFLARE = "<html><title>Attention Required! | Cloudflare</title><div id='cf-error-details'>blocked</div></html>"


class FakeGet:
    def __init__(self, routes):
        self.routes = routes  # list of (substring, response or exception)
        self.calls = []

    def __call__(self, service, url, params=None, timeout=8, headers=None):
        self.calls.append(url)
        for key, resp in self.routes:
            if key in url:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise UpstreamError(service, "unreachable")


@pytest.fixture
def fake(monkeypatch):
    def install(routes):
        f = FakeGet(routes)
        monkeypatch.setattr(pk_feeds, "get_text", f)
        return f

    return install


# --- PMD ------------------------------------------------------------------------


def test_pmd_ok_and_cached(fake):
    f = fake([("motorway", MOTORWAY), ("highway", HIGHWAY)])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "ok" and st.usable
    assert st.issued.isoformat() == "2026-12-17"
    assert st.bulletin.sector_count == 28
    assert "issued 17 Dec 2026" in st.detail
    n = len(f.calls)
    assert pk_feeds.get_pmd_fog(NOW).status == "ok"
    assert len(f.calls) == n  # served from cache


def test_pmd_one_page_down_still_ok(fake):
    fake([("motorway", MOTORWAY), ("highway", UpstreamError("PMD", "timed out"))])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "ok" and next(r.road for r in st.bulletin.roads) == "M1"


def test_pmd_stale_issue_date(fake):
    fake([("motorway", MOTORWAY), ("highway", HIGHWAY)])
    st = pk_feeds.get_pmd_fog(datetime(2026, 12, 21, 13, tzinfo=UTC))
    assert st.status == "stale" and not st.usable
    assert "out of date (issued 17 Dec 2026)" in st.detail


def test_pmd_blocked_is_unavailable_and_failure_is_remembered(fake):
    f = fake([("weather.gov.pk", UpstreamError("PMD", "HTTP 403"))])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "unavailable" and "HTTP 403" in st.detail
    n = len(f.calls)
    assert pk_feeds.get_pmd_fog(NOW).status == "unavailable"
    assert len(f.calls) == n  # no new requests while the failure is cached


def test_pmd_cloudflare_page_with_200(fake):
    fake([("weather.gov.pk", CLOUDFLARE)])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "unavailable" and "firewall" in st.detail


def test_pmd_changed_layout(fake):
    fake([("weather.gov.pk", "<html><body><p>Fog update moved</p></body></html>")])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "unavailable" and "format not recognised" in st.detail


def test_pmd_falls_back_to_last_good(fake):
    from django.core.cache import cache

    fake([("motorway", MOTORWAY), ("highway", HIGHWAY)])
    assert pk_feeds.get_pmd_fog(NOW).status == "ok"
    cache.delete(pk_feeds.PMD_KEY)  # the 1 h copy expires
    fake([("weather.gov.pk", UpstreamError("PMD", "timed out"))])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "cached" and st.usable and st.bulletin is not None
    assert "could not be refreshed (timed out)" in st.detail


def test_pmd_unexpected_exception(fake):
    fake([("weather.gov.pk", RuntimeError("boom"))])
    st = pk_feeds.get_all(NOW)[0]
    assert st.status == "unavailable"


# --- NHMP -----------------------------------------------------------------------


def test_nhmp_direct_ok(fake):
    f = fake([("130.nhmp.gov.pk", ADVISORIES)])
    st = pk_feeds.get_nhmp(datetime(2026, 12, 21, 13, 30, tzinfo=UTC))
    assert st.status == "ok" and st.via == "direct"
    assert {a.id for a in st.advisories} >= {"1897", "1844", "2010"}
    assert "2005" not in {a.id for a in st.advisories}  # expired at 18:23 PKT (13:23 UTC)
    assert f.calls[0].startswith("https://130.nhmp.gov.pk/api/v1/advisories?limit=50")


def test_nhmp_drops_expired(fake):
    fake([("130.nhmp.gov.pk", ADVISORIES)])
    st = pk_feeds.get_nhmp(datetime(2026, 12, 25, tzinfo=UTC))
    ids = {a.id for a in st.advisories}
    assert "1897" in ids  # until 26 Dec
    assert "1844" not in ids and "2010" not in ids


def test_nhmp_direct_blocked_uses_relay(fake):
    f = fake([("r.jina.ai", ADVISORIES), ("130.nhmp.gov.pk", UpstreamError("NHMP", "HTTP 403"))])
    st = pk_feeds.get_nhmp(datetime(2026, 12, 21, 13, tzinfo=UTC))
    assert st.status == "ok" and st.via == "relay"
    assert f.calls[0].startswith("https://130.nhmp")
    assert f.calls[1].startswith("https://r.jina.ai/https://130.nhmp.gov.pk/api/v1/advisories")


def test_nhmp_relay_wrapped_body(fake):
    wrapped = "Title: \n\nURL Source: https://130.nhmp.gov.pk/api/v1/advisories\n\nMarkdown Content:\n" + ADVISORIES
    fake([("r.jina.ai", wrapped), ("130.nhmp.gov.pk", UpstreamError("NHMP", "timed out"))])
    assert pk_feeds.get_nhmp(datetime(2026, 12, 21, 13, tzinfo=UTC)).status == "ok"


def test_nhmp_relay_disabled(fake, settings):
    settings.NHMP_RELAY_URL = ""
    fake([("130.nhmp.gov.pk", UpstreamError("NHMP", "HTTP 403"))])
    st = pk_feeds.get_nhmp(NOW)
    assert st.status == "unavailable" and "HTTP 403" in st.detail


def test_nhmp_invalid_json_everywhere(fake):
    fake([("130.nhmp.gov.pk", "<html>Access Denied</html>")])
    st = pk_feeds.get_nhmp(NOW)
    assert st.status == "unavailable" and "invalid JSON" in st.detail


def test_nhmp_wrong_shape(fake):
    fake([("130.nhmp.gov.pk", json.dumps({"status": "error", "message": "down"}))])
    assert pk_feeds.get_nhmp(NOW).status == "unavailable"


def test_nhmp_follows_cursor(fake, monkeypatch):
    page1 = json.loads(ADVISORIES)
    page1["data"], rest = page1["data"][:4], page1["data"][4:]
    page1["pagination"] = {"next_cursor": 1844, "limit": 4}
    page2 = {"status": "success", "data": rest, "pagination": {"next_cursor": None}}
    f = fake([("cursor=1844", json.dumps(page2)), ("130.nhmp.gov.pk", json.dumps(page1))])
    st = pk_feeds.get_nhmp(datetime(2026, 12, 21, 6, tzinfo=UTC))
    assert len(f.calls) == 2 and "cursor=1844" in f.calls[1]
    assert len(st.advisories) == 10


def test_nhmp_last_good_copy(fake):
    from django.core.cache import cache

    now = datetime(2026, 12, 21, 6, tzinfo=UTC)
    fake([("130.nhmp.gov.pk", ADVISORIES)])
    assert pk_feeds.get_nhmp(now).status == "ok"
    cache.delete(pk_feeds.NHMP_KEY)
    fake([("nhmp", UpstreamError("NHMP", "timed out")), ("jina", UpstreamError("NHMP", "timed out"))])
    st = pk_feeds.get_nhmp(now)
    assert st.status == "cached" and st.advisories
    assert "could not be refreshed" in st.detail


def test_get_all_never_raises(monkeypatch):
    def boom(now=None):
        raise ValueError("bad")

    monkeypatch.setattr(pk_feeds, "get_pmd_fog", boom)
    monkeypatch.setattr(pk_feeds, "get_nhmp", boom)
    fog, adv = pk_feeds.get_all(NOW)
    assert fog.status == adv.status == "unavailable"
    assert fog.payload()["name"] == "PMD fog" and adv.payload()["fetched_at"] is None


# --- PMD relay ------------------------------------------------------------------

MOTORWAY_MD = (FIX / "pmd_motorway_relay.md").read_text()
HIGHWAY_MD = (FIX / "pmd_highway_relay.md").read_text()
RELAY_CLOUDFLARE = (FIX / "pmd_relay_cloudflare.md").read_text()


def test_pmd_direct_403_uses_relay_markdown(fake):
    f = fake(
        [
            ("r.jina.ai/https://weather.gov.pk/nwfc/motorway", MOTORWAY_MD),
            ("r.jina.ai/https://weather.gov.pk/nwfc/highway", HIGHWAY_MD),
            ("https://weather.gov.pk", UpstreamError("PMD", "HTTP 403")),
        ]
    )
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "ok" and st.via == "relay"
    assert st.bulletin.sector_count == 28 and st.issued.isoformat() == "2026-12-17"
    assert any(u.startswith("https://r.jina.ai/https://weather.gov.pk/") for u in f.calls)
    # The direct refusal is remembered: the next fetch goes straight to the relay.
    from django.core.cache import cache

    cache.delete(pk_feeds.PMD_KEY)
    f.calls.clear()
    assert pk_feeds.get_pmd_fog(NOW).status == "ok"
    assert all(u.startswith("https://r.jina.ai/") for u in f.calls)


def test_pmd_direct_timeout_uses_relay(fake):
    fake(
        [
            ("r.jina.ai/https://weather.gov.pk/nwfc/motorway", MOTORWAY_MD),
            ("r.jina.ai/https://weather.gov.pk/nwfc/highway", HIGHWAY_MD),
            ("https://weather.gov.pk", UpstreamError("PMD", "timed out")),
        ]
    )
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "ok" and st.via == "relay"


def test_pmd_firewall_page_uses_relay(fake):
    fake(
        [
            ("r.jina.ai/https://weather.gov.pk/nwfc/motorway", MOTORWAY_MD),
            ("r.jina.ai/https://weather.gov.pk/nwfc/highway", HIGHWAY_MD),
            ("https://weather.gov.pk", CLOUDFLARE),
        ]
    )
    assert pk_feeds.get_pmd_fog(NOW).via == "relay"


def test_pmd_relay_also_blocked_is_unavailable(fake):
    fake([("r.jina.ai", RELAY_CLOUDFLARE), ("https://weather.gov.pk", UpstreamError("PMD", "HTTP 403"))])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "unavailable" and not st.usable
    assert "HTTP 403; relay: blocked by the site's firewall" in st.detail


def test_pmd_direct_ok_does_not_touch_relay(fake):
    f = fake([("motorway", MOTORWAY), ("highway", HIGHWAY)])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.via == "direct"
    assert not any("r.jina.ai" in u for u in f.calls)


def test_pmd_changed_layout_does_not_try_relay(fake):
    f = fake([("weather.gov.pk", "<html><body><p>Fog update moved</p></body></html>")])
    assert pk_feeds.get_pmd_fog(NOW).status == "unavailable"
    assert not any("r.jina.ai" in u for u in f.calls)


def test_pmd_relay_disabled(fake, settings):
    settings.PMD_RELAY_URL = ""
    f = fake([("r.jina.ai", MOTORWAY_MD), ("https://weather.gov.pk", UpstreamError("PMD", "HTTP 403"))])
    st = pk_feeds.get_pmd_fog(NOW)
    assert st.status == "unavailable" and "HTTP 403" in st.detail
    assert not any("r.jina.ai" in u for u in f.calls)


def test_pmd_relay_stale_bulletin_stays_stale(fake):
    fake([("r.jina.ai", MOTORWAY_MD), ("https://weather.gov.pk", UpstreamError("PMD", "HTTP 403"))])
    st = pk_feeds.get_pmd_fog(datetime(2026, 12, 21, 13, tzinfo=UTC))
    assert st.status == "stale" and st.via == "relay"
    assert "issued 17 Dec 2026" in st.detail

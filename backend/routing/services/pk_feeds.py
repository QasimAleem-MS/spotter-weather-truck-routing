"""Pakistan road feeds: PMD fog bulletins and NHMP travel advisories.

Both feeds are optional extras. Every call here is wrapped so that a slow,
blocked or changed source can never break trip planning:

* each source is read directly first; when the site refuses the server (HTTP
  403 / firewall page) or times out, the same public URL is read through a
  reader relay (``PMD_RELAY_URL`` / ``NHMP_RELAY_URL``; empty disables it);
* each request has a short timeout (``PK_FEED_TIMEOUT``, 8 s) and no retries;
* a good result is cached (PMD 1 h, NHMP 10 min) and also kept as a
  *last good* copy for 72 h, used when a later fetch fails;
* a failure is remembered for 5 minutes, so a dead source costs one timeout,
  not one per request;
* the caller always gets a :class:`FeedState` with a status
  (``ok`` / ``cached`` / ``stale`` / ``unavailable``) and a plain-English note.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache

from ..domain import nhmp, pmd_fog
from .http import UpstreamError, get_text

log = logging.getLogger(__name__)

PMD_KEY = "pk:pmd:v2"
PMD_GOOD_KEY = "pk:pmd:good:v2"
PMD_FAIL_KEY = "pk:pmd:fail:v1"
PMD_DIRECT_BLOCKED_KEY = "pk:pmd:direct-blocked:v1"
NHMP_KEY = "pk:nhmp:v1"
NHMP_GOOD_KEY = "pk:nhmp:good:v1"
NHMP_FAIL_KEY = "pk:nhmp:fail:v1"
NHMP_DIRECT_BLOCKED_KEY = "pk:nhmp:direct-blocked:v1"
NHMP_PAGE_LIMIT = 50
NHMP_MAX_PAGES = 4

_BROWSER_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.8",
}


@dataclass
class FeedState:
    name: str  # "PMD fog" | "NHMP advisory"
    status: str  # ok | cached | stale | unavailable
    detail: str
    fetched_at: datetime | None = None
    issued: date | None = None
    bulletin: pmd_fog.FogBulletin | None = None
    advisories: list[nhmp.Advisory] = field(default_factory=list)
    via: str | None = None  # "direct" | "relay"

    @property
    def usable(self) -> bool:
        return self.status in ("ok", "cached")

    def payload(self) -> dict:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "fetched_at": _iso(self.fetched_at),
            "issued": self.issued.isoformat() if self.issued else None,
        }


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z") if dt else None


def pk_today(now: datetime) -> date:
    return (now.astimezone(UTC) + timedelta(hours=5)).date()


def _fmt_day(d: date) -> str:
    return f"{d.day} {d.strftime('%b %Y')}"


# --- PMD fog -------------------------------------------------------------------


_BLOCK_MARKERS = (
    "cf-error-details",
    "Attention Required! | Cloudflare",
    "Target URL returned error 403",  # reader relay reporting the site's refusal
)


def _pmd_page(url: str, via: str) -> pmd_fog.FogBulletin:
    """One PMD page, read directly (HTML) or through the reader relay
    (Markdown/text). Raises UpstreamError with a short reason."""
    if via == "direct":
        body = get_text("PMD", url, timeout=settings.PK_FEED_TIMEOUT, headers=_BROWSER_HEADERS)
    else:
        body = get_text(
            "PMD",
            settings.PMD_RELAY_URL + url,
            timeout=settings.PK_FEED_TIMEOUT,
            headers={"Accept": "text/plain", "X-Return-Format": "markdown"},
        )
    if any(m in body for m in _BLOCK_MARKERS):
        raise UpstreamError("PMD", "blocked by the site's firewall")
    b = pmd_fog.parse_any(body)
    if not b.roads:
        raise UpstreamError("PMD", "page format not recognised")
    return b


def _is_block(message: str) -> bool:
    return message.startswith("HTTP 403") or "firewall" in message


def _pmd_one(url: str) -> tuple[pmd_fog.FogBulletin | None, str | None, str | None]:
    """(bulletin, via, error) for one page: direct first, then the relay when
    the direct read is refused, times out or cannot connect."""
    relay = settings.PMD_RELAY_URL
    direct_err = None
    if not cache.get(PMD_DIRECT_BLOCKED_KEY):
        try:
            return _pmd_page(url, "direct"), "direct", None
        except UpstreamError as exc:
            direct_err = exc.message
        if _is_block(direct_err):
            cache.set(PMD_DIRECT_BLOCKED_KEY, True, 3600)
        elif direct_err == "page format not recognised" or not relay:
            return None, None, direct_err
        log.info("PMD direct fetch failed (%s)%s", direct_err, "; trying relay" if relay else "")
    if not relay:
        return None, None, direct_err or "direct access refused"
    try:
        return _pmd_page(url, "relay"), "relay", None
    except UpstreamError as exc:
        if direct_err is None or direct_err == exc.message:
            return None, None, exc.message
        return None, None, f"{direct_err}; relay: {exc.message}"


def _fetch_pmd() -> tuple[pmd_fog.FogBulletin, str]:
    """Fetch and parse every PMD page; raise UpstreamError if none is usable."""
    urls = settings.PMD_FOG_URLS
    with ThreadPoolExecutor(max_workers=max(1, len(urls))) as pool:
        results = list(pool.map(_pmd_one, urls))
    merged = pmd_fog.merge(*(b for b, _, _ in results))
    if merged is None:
        errors = sorted({e for _, _, e in results if e})
        raise UpstreamError("PMD", errors[0] if errors else "no data")
    vias = {v for b, v, _ in results if b is not None and b.roads}
    return merged, "relay" if "relay" in vias else "direct"


def get_pmd_fog(now: datetime | None = None) -> FeedState:
    now = now or datetime.now(UTC)
    hit = cache.get(PMD_KEY)
    status, detail_prefix = "ok", ""
    if hit is None:
        failed = cache.get(PMD_FAIL_KEY)
        if failed is None:
            try:
                bulletin, via = _fetch_pmd()
                hit = (now, bulletin, via)
                cache.set(PMD_KEY, hit, settings.PMD_CACHE_SECONDS)
                cache.set(PMD_GOOD_KEY, hit, settings.PK_FEED_LAST_GOOD_SECONDS)
            except UpstreamError as exc:
                failed = exc.message
                log.warning("PMD fog feed failed: %s", failed)
                cache.set(PMD_FAIL_KEY, failed, settings.PK_FEED_FAIL_SECONDS)
            except Exception as exc:
                failed = f"unexpected error ({exc.__class__.__name__})"
                log.exception("PMD fog feed crashed")
                cache.set(PMD_FAIL_KEY, failed, settings.PK_FEED_FAIL_SECONDS)
        if hit is None:
            hit = cache.get(PMD_GOOD_KEY)
            if hit is None:
                return FeedState(
                    "PMD fog",
                    "unavailable",
                    f"PMD fog update unavailable ({failed}); fog is not included in the risk.",
                )
            status = "cached"
            detail_prefix = f"PMD fog update could not be refreshed ({failed}); using the copy from "
    fetched_at, bulletin, via = hit
    issued = bulletin.issue_date
    if pmd_fog.is_stale(issued, pk_today(now), settings.PMD_MAX_AGE_DAYS):
        when = f"issued {_fmt_day(issued)}" if issued else "no readable issue date"
        return FeedState(
            "PMD fog",
            "stale",
            f"PMD fog update is out of date ({when}); fog is not included in the risk.",
            fetched_at,
            issued,
            via=via,
        )
    if status == "cached":
        detail = f"{detail_prefix}{_iso(fetched_at)[:16].replace('T', ' ')} UTC (issued {_fmt_day(issued)})."
    else:
        detail = f"PMD fog update issued {_fmt_day(issued)}, {bulletin.sector_count} sectors."
    return FeedState("PMD fog", status, detail, fetched_at, issued, bulletin=bulletin, via=via)


# --- NHMP advisories -----------------------------------------------------------


def _decode_json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        # A reader relay may wrap the body; take the outermost JSON object.
        a, b = text.find("{"), text.rfind("}")
        if a != -1 and b > a:
            try:
                return json.loads(text[a : b + 1])
            except ValueError:
                pass
    raise UpstreamError("NHMP", "invalid JSON response")


def _get_nhmp_json(url: str, via: str):
    if via == "direct":
        text = get_text("NHMP", url, timeout=settings.PK_FEED_TIMEOUT, headers={"Accept": "application/json"})
    else:
        text = get_text(
            "NHMP",
            settings.NHMP_RELAY_URL + url,
            timeout=settings.PK_FEED_TIMEOUT,
            headers={"X-Return-Format": "text", "Accept": "text/plain"},
        )
    data = _decode_json(text)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise UpstreamError("NHMP", "unexpected response shape")
    return data


def _fetch_nhmp_via(via: str) -> list[nhmp.Advisory]:
    advisories: dict[str, nhmp.Advisory] = {}
    cursor = None
    for _ in range(NHMP_MAX_PAGES):
        params = {"limit": NHMP_PAGE_LIMIT}
        if cursor is not None:
            params["cursor"] = cursor
        data = _get_nhmp_json(f"{settings.NHMP_API_URL}?{urlencode(params)}", via)
        for a in nhmp.parse_payload(data):
            advisories[a.id] = a
        cursor = (data.get("pagination") or {}).get("next_cursor")
        if not cursor:
            break
    return list(advisories.values())


def _fetch_nhmp() -> tuple[list[nhmp.Advisory], str]:
    relay = settings.NHMP_RELAY_URL
    if not cache.get(NHMP_DIRECT_BLOCKED_KEY):
        try:
            return _fetch_nhmp_via("direct"), "direct"
        except UpstreamError as exc:
            log.info("NHMP direct fetch failed (%s)%s", exc.message, "; trying relay" if relay else "")
            if exc.message.startswith("HTTP 403"):
                cache.set(NHMP_DIRECT_BLOCKED_KEY, True, 3600)
            if not relay:
                raise
    if not relay:
        raise UpstreamError("NHMP", "direct access refused")
    return _fetch_nhmp_via("relay"), "relay"


def get_nhmp(now: datetime | None = None) -> FeedState:
    now = now or datetime.now(UTC)
    hit = cache.get(NHMP_KEY)
    status, failed = "ok", None
    if hit is None:
        failed = cache.get(NHMP_FAIL_KEY)
        if failed is None:
            try:
                advisories, via = _fetch_nhmp()
                hit = (now, advisories, via)
                cache.set(NHMP_KEY, hit, settings.NHMP_CACHE_SECONDS)
                cache.set(NHMP_GOOD_KEY, hit, settings.PK_FEED_LAST_GOOD_SECONDS)
            except UpstreamError as exc:
                failed = exc.message
                log.warning("NHMP feed failed: %s", failed)
                cache.set(NHMP_FAIL_KEY, failed, settings.PK_FEED_FAIL_SECONDS)
            except Exception as exc:
                failed = f"unexpected error ({exc.__class__.__name__})"
                log.exception("NHMP feed crashed")
                cache.set(NHMP_FAIL_KEY, failed, settings.PK_FEED_FAIL_SECONDS)
        if hit is None:
            hit = cache.get(NHMP_GOOD_KEY)
            if hit is None:
                return FeedState(
                    "NHMP advisory",
                    "unavailable",
                    f"NHMP travel advisories unavailable ({failed}); closures are not checked.",
                )
            status = "cached"
    fetched_at, advisories, via = hit
    live = [
        a for a in advisories if not a.resolved and a.category != "resolved" and (a.expires is None or a.expires > now)
    ]
    if status == "cached":
        stamp = _iso(fetched_at)[:16].replace("T", " ")
        detail = (
            f"NHMP advisories could not be refreshed ({failed}); using the copy from {stamp} UTC "
            f"({len(live)} still active)."
        )
    else:
        detail = f"NHMP advisories: {len(live)} active nationwide."
    return FeedState("NHMP advisory", status, detail, fetched_at, advisories=live, via=via)


def get_all(now: datetime | None = None) -> tuple[FeedState, FeedState]:
    """Both feeds, fetched side by side. Never raises."""
    now = now or datetime.now(UTC)

    def safe(fn, name: str, note: str) -> FeedState:
        try:
            return fn(now)
        except Exception as exc:
            log.exception("%s feed failed", name)
            return FeedState(name, "unavailable", f"{note} ({exc.__class__.__name__}).")

    with ThreadPoolExecutor(max_workers=2) as pool:
        fog = pool.submit(safe, get_pmd_fog, "PMD fog", "PMD fog update unavailable")
        adv = pool.submit(safe, get_nhmp, "NHMP advisory", "NHMP travel advisories unavailable")
        return fog.result(), adv.result()

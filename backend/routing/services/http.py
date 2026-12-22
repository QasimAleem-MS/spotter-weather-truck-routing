"""Shared HTTP session with sane timeouts, a descriptive User-Agent (required
by the OSM-family public services) and a small retry policy."""

from __future__ import annotations

import logging
import os
import socket
import time
from typing import Any

import requests
import urllib3.util.connection as _u3conn
from django.conf import settings

log = logging.getLogger(__name__)

# Some hosts (Render's free tier among them) resolve IPv6 addresses but have no
# IPv6 route, so connections fail with "Network is unreachable". Connect over
# IPv4 unless ALLOW_IPV6=1 is set.
if os.environ.get("ALLOW_IPV6") != "1":
    _u3conn.allowed_gai_family = lambda: socket.AF_INET

_session: requests.Session | None = None


class UpstreamError(Exception):
    """A third-party API failed or returned something unusable."""

    def __init__(self, service: str, message: str, rate_limited: bool = False, limit: str | None = None):
        super().__init__(f"{service}: {message}")
        self.service = service
        self.message = message
        self.rate_limited = rate_limited
        # Which quota was hit when the provider says so: "minute", "hour" or "day".
        self.limit = limit


def quota_kind(body: str) -> str | None:
    """Which quota a 429 body names. Open-Meteo answers, for example,
    {"reason": "Daily API request limit exceeded. Please try again tomorrow."}."""
    text = body.lower()
    if "minutely" in text or "per minute" in text:
        return "minute"
    if "hourly" in text or "per hour" in text:
        return "hour"
    if "daily" in text or "per day" in text or "tomorrow" in text:
        return "day"
    return None


_LIMIT_TEXT = {
    "minute": "per-minute request limit reached",
    "hour": "hourly request limit reached",
    "day": "daily request limit reached",
}


def session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        s.headers["User-Agent"] = settings.HTTP_USER_AGENT
        adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=16)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _session = s
    return _session


def get_json(
    service: str,
    url: str,
    params: dict[str, Any] | None = None,
    timeout: float = 20,
    retries: int = 2,
    headers: dict[str, str] | None = None,
) -> Any:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = session().get(url, params=params, timeout=timeout, headers=headers)
            if r.status_code == 429:
                kind = quota_kind(r.text)
                if kind:
                    # A named quota (per minute, hour or day): retrying within
                    # seconds cannot succeed, so fail fast and say which one.
                    raise UpstreamError(service, _LIMIT_TEXT[kind], rate_limited=True, limit=kind)
            if r.status_code == 429 or r.status_code >= 500:
                last = UpstreamError(service, f"HTTP {r.status_code}")
                time.sleep(0.6 * (attempt + 1))
                continue
            if r.status_code >= 400:
                detail = r.text[:200]
                raise UpstreamError(service, f"HTTP {r.status_code}: {detail}")
            return r.json()
        except (requests.Timeout, requests.ConnectionError) as exc:
            last = exc
            log.warning("%s request failed (attempt %s): %s", service, attempt + 1, exc)
            time.sleep(0.4 * (attempt + 1))
        except ValueError as exc:  # invalid JSON
            raise UpstreamError(service, "invalid JSON response") from exc
    if isinstance(last, UpstreamError):
        if "429" in last.message:
            last.rate_limited = True
        raise last
    raise UpstreamError(service, f"unreachable ({last})")


def get_text(
    service: str,
    url: str,
    params: dict[str, Any] | None = None,
    timeout: float = 8,
    headers: dict[str, str] | None = None,
) -> str:
    """One GET, no retries, for optional feeds that must fail fast."""
    try:
        r = session().get(url, params=params, timeout=timeout, headers=headers)
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise UpstreamError(service, "timed out" if isinstance(exc, requests.Timeout) else "unreachable") from exc
    except requests.RequestException as exc:
        raise UpstreamError(service, f"request failed ({exc.__class__.__name__})") from exc
    if r.status_code == 429:
        raise UpstreamError(service, "HTTP 429", rate_limited=True)
    if r.status_code >= 400:
        raise UpstreamError(service, f"HTTP {r.status_code}")
    return r.text

"""Shared HTTP session with sane timeouts, a descriptive User-Agent (required
by the OSM-family public services) and a small retry policy."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests
from django.conf import settings

log = logging.getLogger(__name__)

_session: requests.Session | None = None


class UpstreamError(Exception):
    """A third-party API failed or returned something unusable."""

    def __init__(self, service: str, message: str, rate_limited: bool = False):
        super().__init__(f"{service}: {message}")
        self.service = service
        self.message = message
        self.rate_limited = rate_limited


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
    service: str, url: str, params: dict[str, Any] | None = None, timeout: float = 20, retries: int = 2
) -> Any:
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = session().get(url, params=params, timeout=timeout)
            if r.status_code == 429 and "minutely" in r.text.lower():
                # Open-Meteo's per-minute quota: retrying within seconds cannot succeed.
                raise UpstreamError(service, "free-tier rate limit reached", rate_limited=True)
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

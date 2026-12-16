"""Capture README screenshots from a running instance.

    python scripts/screenshots.py http://127.0.0.1:8000 [desktop|winter|wind|mobile]

Requires `pip install playwright requests && playwright install chromium`.
Set SHOTS_PROXY_VIA_PYTHON=1 when the browser cannot reach map tiles directly
(for example behind an authenticating proxy); third-party requests are then
fetched with `requests`, which honours the usual proxy environment.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from pathlib import Path

import requests
from playwright.async_api import BrowserContext, Page, Route, async_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PART = sys.argv[2] if len(sys.argv) > 2 else "all"
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]


async def _via_python(route: Route) -> None:
    url = route.request.url
    if url.startswith(BASE):
        await route.continue_()
        return
    try:
        headers = {k: v for k, v in route.request.headers.items() if k.lower() in ("referer", "user-agent", "accept")}
        r = await asyncio.to_thread(requests.get, url, headers=headers, timeout=20)
        await route.fulfill(
            status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "")}
        )
    except requests.RequestException:
        await route.abort()


async def prepare(ctx: BrowserContext) -> None:
    if os.environ.get("SHOTS_PROXY_VIA_PYTHON"):
        await ctx.route("**/*", _via_python)


async def run_demo(page: Page, title: str) -> None:
    await page.get_by_role("button", name=title).first.click()
    await page.wait_for_selector(".route-card", timeout=90_000)
    await page.wait_for_selector(".heat-status >> text=cells", state="attached", timeout=90_000)
    await page.mouse.move(5, 5)  # no accidental hover highlight
    await settle(page)


async def settle(page: Page) -> None:
    """Wait until the map has stopped moving and every tile has loaded and
    faded in. A tile drawn at any width other than 256 px means the map is
    still between zoom levels, which reads as blurry labels. The map counts as
    still once its pane and zoom transforms are unchanged for three polls in a
    row, and finite CSS animations (panel and dock entrances) are done."""
    await page.wait_for_timeout(1500)
    js = """() => {
        const tiles = [...document.querySelectorAll('.leaflet-tile-container img')]
        const ready = tiles.length > 0 && tiles.every((t) =>
            t.classList.contains('leaflet-tile-loaded') &&
            getComputedStyle(t).opacity === '1' &&
            Math.abs(t.getBoundingClientRect().width - 256) < 0.5)
        const anims = document.getAnimations().filter((a) =>
            a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity)
        const pane = document.querySelector('.leaflet-map-pane')
        const key = (pane?.style.transform || '') + '|' +
            [...document.querySelectorAll('.leaflet-tile-container')].map((c) => c.style.transform).join(';')
        window.__still = key === window.__lastKey ? (window.__still || 0) + 1 : 0
        window.__lastKey = key
        return ready && anims.length === 0 && window.__still >= 3
    }"""
    with contextlib.suppress(Exception):  # a slow tile should not abort the run
        await page.wait_for_function(js, timeout=40_000, polling=500)
    await page.wait_for_timeout(800)


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    logs: list[str] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=ARGS)
        if PART in ("all", "desktop", "winter", "wind"):
            ctx = await browser.new_context(viewport={"width": 1512, "height": 900}, device_scale_factor=2)
            await prepare(ctx)
            page = await ctx.new_page()
            page.on("console", lambda m: logs.append(f"{m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: logs.append(f"PAGEERROR {e}"))
            await page.goto(BASE, wait_until="networkidle")
            await page.wait_for_timeout(1500)
        if PART in ("all", "desktop"):
            await page.screenshot(path=OUT / "01-empty.png")
            await run_demo(page, "Dallas → Denver")
            await page.screenshot(path=OUT / "02-plan.png")
            # Scrub the forecast to +9h and switch the heatmap to wind.
            await page.get_by_role("radio", name="Wind").click()
            await page.locator(".scrubber").fill("9")
            await page.wait_for_timeout(800)
            await page.screenshot(path=OUT / "03-heatmap-wind.png")
            # Click a checkpoint tick on the timeline: the map flies there and opens its popup.
            ticks = page.locator(".tl-cp")
            n = await ticks.count()
            await ticks.nth(min(n - 1, n // 2)).dispatch_event("pointerdown")
            await settle(page)
            await page.screenshot(path=OUT / "04-checkpoint.png")
        if PART in ("all", "winter"):
            await run_demo(page, "Chicago → Minneapolis")
            await page.screenshot(path=OUT / "05-winter.png")
        if PART in ("all", "wind"):
            await run_demo(page, "Salt Lake City → Cheyenne")
            await page.screenshot(path=OUT / "06-wind-corridor.png")
        if PART in ("all", "mobile"):
            mobile = await browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            await prepare(mobile)
            mp = await mobile.new_page()
            await mp.goto(BASE, wait_until="networkidle")
            await run_demo(mp, "Dallas → Denver")
            await mp.screenshot(path=OUT / "07-mobile.png", full_page=False)
        await browser.close()
    for line in logs:
        print(line)


if __name__ == "__main__":
    asyncio.run(main())

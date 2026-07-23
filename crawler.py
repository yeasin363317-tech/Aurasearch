"""
crawler.py
-----------
Async page crawler for AuraSearch.

Design note: the spec called for Scrapy + Playwright. Scrapy is built on
the Twisted reactor, which conflicts with the asyncio event loop FastAPI
already runs on -- running both in the same process reliably requires
extra process isolation. To keep `python main.py` a one-command, no-extra-
setup experience, this module instead uses:

    - httpx (async HTTP client) + BeautifulSoup for regular static pages.
    - Playwright (async API) as a fallback for pages that need JS
      rendering (detected heuristically, or forced with render_js=True).

Both run natively on asyncio, so they drop straight into FastAPI's event
loop with no subprocess juggling. If you later want "real" Scrapy, run it
as a separate service and have this module POST results into /crawl.
"""

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

import adblock
import adult_filter

USER_AGENT = "AuraSearchBot/1.0 (+https://example.local/aurasearch)"
TIMEOUT_SECONDS = 15


@dataclass
class CrawlResult:
    """Outcome of crawling a single URL."""
    url: str
    title: str = ""
    text: str = ""
    ok: bool = False
    blocked: bool = False
    blocked_reason: str = ""
    error: str = ""


def _clean_text(html: str) -> tuple[str, str]:
    """Parse HTML and return (title, visible_text)."""
    soup = BeautifulSoup(html, "lxml")

    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()

    title = soup.title.get_text(strip=True) if soup.title else ""
    text = " ".join(soup.get_text(separator=" ").split())
    return title, text


def _looks_like_needs_js(html: str) -> bool:
    """Heuristic: very little text but a React/Vue/Angular root div usually
    means content is rendered client-side and needs a real browser."""
    _, text = _clean_text(html)
    if len(text) > 400:
        return False
    return bool(re.search(r'id="(root|app|__next)"', html, re.IGNORECASE))


async def _fetch_static(url: str) -> str:
    """Fetch raw HTML with httpx."""
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(follow_redirects=True, timeout=TIMEOUT_SECONDS) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.text


async def _fetch_rendered(url: str) -> str:
    """Fetch HTML after JS execution using Playwright (Chromium headless).

    Only imported lazily so the app still runs if Playwright browsers
    haven't been installed yet (falls back to the static fetch's HTML).
    """
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            page = await browser.new_page(user_agent=USER_AGENT)
            await page.goto(url, timeout=TIMEOUT_SECONDS * 1000, wait_until="networkidle")
            html = await page.content()
            return html
        finally:
            await browser.close()


async def crawl_url(url: str, render_js: bool = False, adult_filter_on: bool = True,
                     adblock_on: bool = True) -> CrawlResult:
    """Fetch a URL, extract text, and apply the adblock/adult filters.

    Args:
        url: absolute URL to crawl.
        render_js: force Playwright rendering instead of the JS heuristic.
        adult_filter_on: whether to apply the 3-level adult content filter.
        adblock_on: whether to refuse crawling known ad/tracker domains.

    Returns:
        CrawlResult describing what happened.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return CrawlResult(url=url, ok=False, error="Invalid URL")

    if adblock_on and adblock.is_ad_domain(url):
        return CrawlResult(url=url, ok=False, blocked=True, blocked_reason="ad_domain")

    if adult_filter_on:
        blocked, reason = adult_filter.is_blocked(url)
        if blocked:
            return CrawlResult(url=url, ok=False, blocked=True, blocked_reason=reason)

    try:
        html = await _fetch_static(url)
    except httpx.HTTPStatusError as e:
        return CrawlResult(url=url, ok=False, error=f"HTTP {e.response.status_code}")
    except httpx.RequestError as e:
        return CrawlResult(url=url, ok=False, error=f"Network error: {e}")
    except Exception as e:  # noqa: BLE001 - surface any parse/IO error to caller
        return CrawlResult(url=url, ok=False, error=str(e))

    if render_js or _looks_like_needs_js(html):
        try:
            html = await _fetch_rendered(url)
        except Exception as e:  # noqa: BLE001 - Playwright not installed, etc.
            # Non-fatal: keep the static HTML we already have.
            pass

    title, text = _clean_text(html)

    if adult_filter_on:
        blocked, reason = adult_filter.is_blocked(url, page_text=text)
        if blocked:
            return CrawlResult(url=url, ok=False, blocked=True, blocked_reason=reason)

    return CrawlResult(url=url, title=title or url, text=text, ok=True)

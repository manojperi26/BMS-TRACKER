"""Respectful HTTPX and Playwright fetchers for BookMyShow.

- Never bypasses CAPTCHAs, Turnstile, or WAF protections.
- Enforces minimum spacing between outbound requests to avoid hammering the site.
- Reports explicit error codes when blocked (e.g., WAF_BLOCKED, RATE_LIMITED, TIMEOUT).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.monitors.parsers import detect_waf_block
from backend.security import validate_safe_bms_url

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class RateLimiter:
    """Async minimum-gap rate limiter shared across monitoring tasks."""

    def __init__(self, min_gap_seconds: float = 5.0) -> None:
        self._min_gap = max(0.0, min_gap_seconds)
        self._lock = asyncio.Lock()
        self._last_ts = 0.0

    async def wait(self) -> None:
        if self._min_gap <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_ts
            if self._last_ts > 0 and elapsed < self._min_gap:
                await asyncio.sleep(self._min_gap - elapsed)
            self._last_ts = time.monotonic()


_global_rate_limiter = RateLimiter(min_gap_seconds=5.0)


def configure_rate_limiter(min_gap_seconds: float) -> None:
    global _global_rate_limiter
    _global_rate_limiter = RateLimiter(min_gap_seconds=min_gap_seconds)


@dataclass
class FetchResult:
    ok: bool
    method: str  # httpx | playwright
    url: str
    html: str = ""
    http_status: int | None = None
    captured_json: list[Any] = field(default_factory=list)
    error_code: str = ""
    error_message: str = ""
    duration_ms: int = 0


async def fetch_with_httpx(url: str, timeout_seconds: int = 20) -> FetchResult:
    """Fetch a validated BookMyShow URL using async HTTPX."""
    safe_url = validate_safe_bms_url(url)
    await _global_rate_limiter.wait()
    started = time.monotonic()

    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-IN,en;q=0.9",
        "Upgrade-Insecure-Requests": "1",
    }

    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=True,
            max_redirects=5,
            headers=headers,
        ) as client:
            response = await client.get(safe_url)
            # Re-validate final URL after redirects to guard against off-domain redirects
            validate_safe_bms_url(str(response.url))
            duration_ms = int((time.monotonic() - started) * 1000)

            resp_headers = {k: v for k, v in response.headers.items()}
            blocked, reason = detect_waf_block(response.text, response.status_code, resp_headers)
            if blocked:
                return FetchResult(
                    ok=False,
                    method="httpx",
                    url=str(response.url),
                    http_status=response.status_code,
                    error_code="RATE_LIMITED" if response.status_code == 429 else "WAF_BLOCKED",
                    error_message=reason,
                    duration_ms=duration_ms,
                )

            if response.status_code >= 400:
                return FetchResult(
                    ok=False,
                    method="httpx",
                    url=str(response.url),
                    http_status=response.status_code,
                    error_code=f"HTTP_{response.status_code}",
                    error_message=f"BookMyShow returned HTTP {response.status_code}.",
                    duration_ms=duration_ms,
                )

            return FetchResult(
                ok=True,
                method="httpx",
                url=str(response.url),
                html=response.text,
                http_status=response.status_code,
                duration_ms=duration_ms,
            )
    except httpx.TimeoutException:
        return FetchResult(
            ok=False,
            method="httpx",
            url=safe_url,
            error_code="TIMEOUT",
            error_message=f"Request timed out after {timeout_seconds}s.",
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except ValueError as exc:
        return FetchResult(
            ok=False,
            method="httpx",
            url=safe_url,
            error_code="INVALID_URL",
            error_message=str(exc),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except Exception as exc:
        return FetchResult(
            ok=False,
            method="httpx",
            url=safe_url,
            error_code="NETWORK_ERROR",
            error_message=f"Network error: {exc}",
            duration_ms=int((time.monotonic() - started) * 1000),
        )


async def fetch_with_playwright(
    url: str,
    timeout_seconds: int = 25,
    headless: bool = True,
) -> FetchResult:
    """Render a validated BookMyShow URL in Playwright Chromium and capture public JSON responses."""
    safe_url = validate_safe_bms_url(url)
    await _global_rate_limiter.wait()
    started = time.monotonic()

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return FetchResult(
            ok=False,
            method="playwright",
            url=safe_url,
            error_code="PLAYWRIGHT_MISSING",
            error_message="Playwright package is not installed. Run: pip install playwright && playwright install chromium",
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    captured_json: list[Any] = []

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=headless, args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                context = await browser.new_context(
                    user_agent=_USER_AGENT,
                    locale="en-IN",
                    timezone_id="Asia/Kolkata",
                    viewport={"width": 1366, "height": 900},
                )
                page = await context.new_page()

                async def _on_response(resp: Any) -> None:
                    try:
                        ctype = (resp.headers.get("content-type") or "").lower()
                        rurl = (resp.url or "").lower()
                        if "application/json" in ctype and any(
                            k in rurl for k in ("seat", "layout", "showtime", "session", "venue")
                        ):
                            data = await resp.json()
                            if isinstance(data, dict):
                                captured_json.append(data)
                    except Exception:
                        pass

                page.on("response", _on_response)

                response = await page.goto(
                    safe_url,
                    wait_until="domcontentloaded",
                    timeout=timeout_seconds * 1000,
                )
                # Give client-side JS a brief moment to hydrate without trying to solve challenges
                await page.wait_for_timeout(2500)

                final_url = page.url
                validate_safe_bms_url(final_url)
                html = await page.content()
                status_code = response.status if response else None
                resp_headers = dict(response.headers) if response else {}

                blocked, reason = detect_waf_block(html, status_code, resp_headers)
                if blocked:
                    return FetchResult(
                        ok=False,
                        method="playwright",
                        url=final_url,
                        http_status=status_code,
                        error_code="RATE_LIMITED" if status_code == 429 else "WAF_BLOCKED",
                        error_message=reason,
                        duration_ms=int((time.monotonic() - started) * 1000),
                    )

                return FetchResult(
                    ok=True,
                    method="playwright",
                    url=final_url,
                    html=html,
                    http_status=status_code,
                    captured_json=captured_json,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
            finally:
                await browser.close()
    except Exception as exc:
        msg = str(exc)
        if "Executable doesn't exist" in msg:
            code = "CHROMIUM_MISSING"
            msg = "Playwright Chromium browser binary is missing. Run: playwright install chromium"
        elif "Timeout" in msg:
            code = "TIMEOUT"
        else:
            code = "PLAYWRIGHT_ERROR"
        return FetchResult(
            ok=False,
            method="playwright",
            url=safe_url,
            error_code=code,
            error_message=msg[:500],
            duration_ms=int((time.monotonic() - started) * 1000),
        )


async def fetch_bms_page(
    url: str,
    fetch_mode: str = "auto",
    url_type: str = "movie",
    playwright_enabled: bool = True,
    playwright_headless: bool = True,
    timeout_seconds: int = 20,
) -> FetchResult:
    """Smart fetcher respecting configured mode and refusing to bypass WAF/CAPTCHAs."""
    mode = (fetch_mode or "auto").lower()

    if mode == "playwright":
        return await fetch_with_playwright(
            url, timeout_seconds=max(timeout_seconds, 25), headless=playwright_headless
        )

    if mode == "httpx":
        return await fetch_with_httpx(url, timeout_seconds=timeout_seconds)

    # Auto mode: use Playwright directly for JS-heavy seat-layout pages when enabled
    if url_type == "seat_layout" and playwright_enabled:
        return await fetch_with_playwright(
            url, timeout_seconds=max(timeout_seconds, 25), headless=playwright_headless
        )

    res = await fetch_with_httpx(url, timeout_seconds=timeout_seconds)
    if res.ok:
        return res

    # Only fall back to Playwright on generic non-block failures or empty SPA shell;
    # if explicitly blocked by Cloudflare/WAF, report honestly without hammering twice.
    if res.error_code in ("WAF_BLOCKED", "RATE_LIMITED"):
        logger.warning("Respecting BookMyShow/WAF block for %s: %s", url, res.error_message)
        return res

    if playwright_enabled:
        logger.info("HTTPX failed (%s) for %s; trying Playwright renderer", res.error_code, url)
        return await fetch_with_playwright(
            url, timeout_seconds=max(timeout_seconds, 25), headless=playwright_headless
        )
    return res

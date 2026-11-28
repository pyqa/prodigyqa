"""Check pages by URL, without writing a test: the engine behind ``prodigyqa check``."""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from prodigyqa.nfr.checks import Thresholds, check_page
from prodigyqa.nfr.probe import PageProbe
from prodigyqa.nfr.visit import redact_url
from prodigyqa.results import Category, CheckResult, Status

BROWSER_HINT = (
    "Checking URLs needs the browser extra. Install it with:\n"
    "    pip install 'prodigyqa[ui]'\n"
    "    playwright install chromium"
)


class BrowserUnavailableError(RuntimeError):
    """Playwright or its browser is missing. The message says how to install them."""


def check_urls(
    urls: Iterable[str],
    thresholds: Thresholds | None = None,
    *,
    browser: str = "chromium",
    timeout_s: float = 30.0,
) -> list[CheckResult]:
    """Load each URL once in a fresh browser context and run every NFR check on it."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserUnavailableError(BROWSER_HINT) from exc

    def _check_one(
        context: Any, url: str, limits: Thresholds | None, timeout: float
    ) -> list[CheckResult]:
        page = context.new_page()
        page.set_default_timeout(timeout * 1000)
        probe = PageProbe(page)
        started = time.perf_counter()
        try:
            response = page.goto(url, wait_until="load")
        except PlaywrightError as exc:
            return [
                CheckResult(
                    "page loads",
                    Category.RELIABILITY,
                    Status.FAILED,
                    target=redact_url(url),
                    message=str(exc).splitlines()[0],
                    hint="Check the URL is right and the site is up from this machine.",
                )
            ]
        checks = check_page(probe.collect(response), limits)
        elapsed = round(time.perf_counter() - started, 3)
        for check in checks:
            check.duration_s = elapsed
        return checks

    results: list[CheckResult] = []
    with sync_playwright() as p:
        try:
            launched = getattr(p, browser).launch()
        except PlaywrightError as exc:
            msg = (
                f"{browser} is not installed for Playwright. Install it with:\n"
                f"    playwright install {browser}"
            )
            raise BrowserUnavailableError(msg) from exc
        try:
            for url in urls:
                context = launched.new_context()
                try:
                    results.extend(_check_one(context, url, thresholds, timeout_s))
                finally:
                    context.close()
        finally:
            launched.close()
    return results

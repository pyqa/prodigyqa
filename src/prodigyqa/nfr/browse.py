"""Check pages by URL, without writing a test: the engine behind ``prodigyqa check``."""

from __future__ import annotations

import time
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from prodigyqa.nfr.checks import Thresholds, check_page
from prodigyqa.nfr.probe import PageProbe
from prodigyqa.nfr.visit import redact_url
from prodigyqa.results import Category, CheckResult, Status

if TYPE_CHECKING:
    from prodigyqa.config import CrawlConfig
    from prodigyqa.crawl.site import PageContent

BROWSER_HINT = (
    "Checking URLs needs the browser extra. Install it with:\n"
    "    pip install 'prodigyqa[ui]'\n"
    "    playwright install chromium"
)


_CONTENT_JS = """
() => ({
  links: Array.from(document.querySelectorAll('a[href], area[href]'), (a) => a.href),
  text: document.body ? document.body.innerText : '',
  lang: document.documentElement.lang || '',
})
"""
"""What a crawl reads from each page: its links, visible text and language."""


class BrowserUnavailableError(RuntimeError):
    """Playwright or its browser is missing. The message says how to install them."""


def _content(page: Any, url: str, status: int | None) -> PageContent:
    from prodigyqa.crawl.site import PageContent

    raw = page.evaluate(_CONTENT_JS)
    return PageContent(
        url=url,
        status=status,
        links=tuple(str(link) for link in raw.get("links", [])),
        text=str(raw.get("text", "")),
        lang=str(raw.get("lang", "")),
    )


def check_urls(
    urls: Iterable[str],
    thresholds: Thresholds | None = None,
    *,
    browser: str = "chromium",
    timeout_s: float = 30.0,
    crawl: CrawlConfig | None = None,
    base: Path | None = None,
) -> list[CheckResult]:
    """Load each URL once in a fresh browser context and run every NFR check on it.

    With ``crawl`` enabled, the pages each URL links to on the same site are
    checked too, then every link is followed and the text spell-checked.
    ``base`` is where the crawl's word files are read from.
    """
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserUnavailableError(BROWSER_HINT) from exc

    crawling = crawl is not None and crawl.enabled

    def _check_one(
        context: Any, url: str, limits: Thresholds | None, timeout: float
    ) -> tuple[list[CheckResult], PageContent | None]:
        page = context.new_page()
        page.set_default_timeout(timeout * 1000)
        probe = PageProbe(page)
        started = time.perf_counter()
        try:
            response = page.goto(url, wait_until="load")
        except PlaywrightError as exc:
            failed = CheckResult(
                "page loads",
                Category.RELIABILITY,
                Status.FAILED,
                target=redact_url(url),
                message=str(exc).splitlines()[0],
                hint="Check the URL is right and the site is up from this machine.",
            )
            return [failed], None
        checks = check_page(probe.collect(response), limits)
        elapsed = round(time.perf_counter() - started, 3)
        for check in checks:
            check.duration_s = elapsed
        content = None
        if crawling:
            status = response.status if response is not None else None
            content = _content(page, page.url, status)
        return checks, content

    results: list[CheckResult] = []
    sites: list[list[PageContent]] = []
    with sync_playwright() as p:
        try:
            launched = getattr(p, browser).launch()
        except PlaywrightError as exc:
            msg = (
                f"{browser} is not installed for Playwright. Install it with:\n"
                f"    playwright install {browser}"
            )
            raise BrowserUnavailableError(msg) from exc

        def load(url: str) -> tuple[list[CheckResult], PageContent | None]:
            context = launched.new_context()
            try:
                return _check_one(context, url, thresholds, timeout_s)
            finally:
                context.close()

        try:
            if crawling and crawl is not None:
                from prodigyqa.crawl.site import crawl as walk

                for url in urls:
                    walked = walk([url], load, max_pages=crawl.max_pages, exclude=crawl.exclude)
                    results.extend(walked.checks)
                    sites.append(walked.pages)
            else:
                for url in urls:
                    results.extend(load(url)[0])
        finally:
            launched.close()
    if crawling and crawl is not None:
        from prodigyqa.crawl import check_site

        for site in sites:
            results.extend(check_site(site, crawl, base=base or Path.cwd()))
    return results

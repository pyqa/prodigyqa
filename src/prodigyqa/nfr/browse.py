"""Check pages by URL, without writing a test: the engine behind ``prodigyqa check``."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, Any

from prodigyqa.nfr.checks import Thresholds, check_page
from prodigyqa.nfr.probe import PageProbe
from prodigyqa.nfr.visit import redact_url
from prodigyqa.results import Category, CheckResult, Status
from prodigyqa.visual.check import CAPTURE_JS

if TYPE_CHECKING:
    from prodigyqa.config import CrawlConfig, SeleniumConfig
    from prodigyqa.crawl.site import PageContent
    from prodigyqa.visual.check import PageShots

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


Load = Callable[[str], "tuple[list[CheckResult], PageContent | None]"]
"""Loads one URL: its NFR checks, and what a crawl reads from it when crawling."""


def _content(raw: Mapping[str, Any], url: str, status: int | None) -> PageContent:
    from prodigyqa.crawl.site import PageContent

    return PageContent(
        url=url,
        status=status,
        links=tuple(str(link) for link in raw.get("links", [])),
        text=str(raw.get("text", "")),
        lang=str(raw.get("lang", "")),
    )


def _load_failed(url: str, error: str) -> list[CheckResult]:
    return [
        CheckResult(
            "page loads",
            Category.RELIABILITY,
            Status.FAILED,
            target=redact_url(url),
            message=error.splitlines()[0] if error else "The page didn't load.",
            hint="Check the URL is right and the site is up from this machine.",
        )
    ]


def _timed(checks: list[CheckResult], started: float) -> list[CheckResult]:
    elapsed = round(time.perf_counter() - started, 3)
    for check in checks:
        check.duration_s = elapsed
    return checks


@contextlib.contextmanager
def _playwright(
    browser: str,
    thresholds: Thresholds | None,
    timeout_s: float,
    crawling: bool,
    shots: PageShots | None = None,
) -> Iterator[Load]:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise BrowserUnavailableError(BROWSER_HINT) from exc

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
                page = context.new_page()
                page.set_default_timeout(timeout_s * 1000)
                probe = PageProbe(page)
                started = time.perf_counter()
                try:
                    response = page.goto(url, wait_until="load")
                except PlaywrightError as exc:
                    return _load_failed(url, str(exc)), None
                checks = _timed(check_page(probe.collect(response), thresholds), started)
                if shots is not None:
                    try:
                        masks = page.evaluate(CAPTURE_JS, list(shots.settings.mask))
                        checks.append(shots.check(url, page.screenshot(), masks))
                    except PlaywrightError as exc:
                        checks.append(shots.failed(url, str(exc)))
                if not crawling:
                    return checks, None
                status = response.status if response is not None else None
                return checks, _content(page.evaluate(_CONTENT_JS), page.url, status)
            finally:
                context.close()

        try:
            yield load
        finally:
            launched.close()


@contextlib.contextmanager
def _selenium(
    settings: SeleniumConfig,
    thresholds: Thresholds | None,
    timeout_s: float,
    crawling: bool,
    shots: PageShots | None = None,
) -> Iterator[Load]:
    try:
        from selenium.common.exceptions import WebDriverException
    except ImportError as exc:
        from prodigyqa.ui.selenium import INSTALL_HINT

        raise BrowserUnavailableError(INSTALL_HINT) from exc
    from prodigyqa.nfr.probe import BiDiUnavailableError, SeleniumProbe
    from prodigyqa.ui.selenium import ElementError, start_driver

    try:
        driver = start_driver(settings)
    except (WebDriverException, ElementError) as exc:
        msg = f"Selenium couldn't start {settings.browser}: {str(exc).strip().splitlines()[0]}"
        raise BrowserUnavailableError(msg) from exc
    try:
        try:
            probe = SeleniumProbe(driver)
        except BiDiUnavailableError as exc:
            raise BrowserUnavailableError(str(exc)) from exc
        driver.set_page_load_timeout(timeout_s)

        def load(url: str) -> tuple[list[CheckResult], PageContent | None]:
            started = time.perf_counter()
            try:
                driver.get(url)
            except WebDriverException as exc:
                return _load_failed(url, str(exc.msg or exc)), None
            visit = probe.collect()
            checks = _timed(check_page(visit, thresholds), started)
            if shots is not None:
                try:
                    script = f"return ({CAPTURE_JS})(arguments[0])"
                    masks = driver.execute_script(script, list(shots.settings.mask))
                    checks.append(shots.check(url, driver.get_screenshot_as_png(), masks))
                except WebDriverException as exc:
                    checks.append(shots.failed(url, str(exc.msg or exc)))
            content = None
            if crawling:
                raw = driver.execute_script(f"return ({_CONTENT_JS})()") or {}
                content = _content(raw, str(driver.current_url), visit.status)
            driver.delete_all_cookies()  # so each page starts as a first visit
            return checks, content

        yield load
    finally:
        driver.quit()


def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def check_urls(
    urls: Iterable[str],
    thresholds: Thresholds | None = None,
    *,
    browser: str = "chromium",
    timeout_s: float = 30.0,
    crawl: CrawlConfig | None = None,
    base: Path | None = None,
    selenium: SeleniumConfig | None = None,
    shots: PageShots | None = None,
) -> list[CheckResult]:
    """Load each URL once and run every NFR check on it.

    Pages load in a fresh Playwright context, or, given ``selenium`` settings,
    in one Selenium browser whose cookies are cleared between pages. With
    ``crawl`` enabled, the pages each URL links to on the same site are checked
    too, then every link is followed and the text spell-checked. ``base`` is
    where the crawl's word files are read from. With ``shots``, each page is
    also screenshotted and held to its approved baseline.

    Called where an asyncio loop is running, such as a test that also uses
    pytest-playwright's fixtures or a notebook, the pages load in a thread of
    their own, because Playwright's sync API can't run inside a loop.
    """
    if _loop_running():
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="prodigyqa-check") as pool:
            return pool.submit(
                check_urls,
                list(urls),
                thresholds,
                browser=browser,
                timeout_s=timeout_s,
                crawl=crawl,
                base=base,
                selenium=selenium,
                shots=shots,
            ).result()
    crawling = crawl is not None and crawl.enabled
    loader = (
        _selenium(selenium, thresholds, timeout_s, crawling, shots)
        if selenium is not None
        else _playwright(browser, thresholds, timeout_s, crawling, shots)
    )
    results: list[CheckResult] = []
    sites: list[list[PageContent]] = []
    with loader as load:
        if crawling and crawl is not None:
            from prodigyqa.crawl.site import crawl as walk

            for url in urls:
                walked = walk([url], load, max_pages=crawl.max_pages, exclude=crawl.exclude)
                results.extend(walked.checks)
                sites.append(walked.pages)
        else:
            for url in urls:
                results.extend(load(url)[0])
    if crawling and crawl is not None:
        from prodigyqa.crawl import check_site

        for site in sites:
            results.extend(check_site(site, crawl, base=base or Path.cwd()))
    return results

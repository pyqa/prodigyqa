"""The Selenium backend in a real Chrome: the same tests the Playwright backend passes.

They need Google Chrome or Chromium on the PATH. Selenium Manager fetches the
matching driver. Locally they skip without Chrome; in CI they fail instead.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from prodigyqa.config import SeleniumConfig
from prodigyqa.nfr.browse import check_urls
from prodigyqa.results import Status
from prodigyqa.ui.selenium import ElementError, SeleniumUI, start_driver

_CHROME = SeleniumConfig()  # headless Chrome on this machine
_CHROMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")


def _need_chrome() -> None:
    if any(shutil.which(name) for name in _CHROMES):
        return
    if os.environ.get("PRODIGYQA_REQUIRE_BROWSER") == "1":
        pytest.fail("Browser required but unavailable: Chrome is not on the PATH", pytrace=False)
    pytest.skip("Chrome is not installed, so the Selenium backend can't be tried")


@pytest.fixture(scope="module")
def driver() -> Iterator[Any]:
    _need_chrome()
    started = start_driver(SeleniumConfig())
    try:
        yield started
    finally:
        started.quit()


@pytest.fixture
def sel(driver: Any) -> SeleniumUI:
    driver.get("about:blank")
    return SeleniumUI(driver, timeout_s=5)


def test_sign_in_with_readable_locators(sel: SeleniumUI, site_url: str) -> None:
    sel.open(f"{site_url}/index.html")
    sel.find(label="Email").fill("me@example.com")
    sel.find(role="button", name="Sign in").click()
    sel.expect(sel.find(text="Welcome back")).to_be_visible()
    sel.expect(sel.page).to_have_title("Demo shop")


def test_every_locator_strategy_finds_its_element(sel: SeleniumUI, site_url: str) -> None:
    sel.open(f"{site_url}/index.html")
    sel.expect(sel.find(placeholder="you@example.com")).to_be_visible()
    sel.expect(sel.find(test_id="cart")).to_have_text("Cart (0)")
    sel.expect(sel.find(css="main > h1")).to_have_text("Demo shop")
    sel.expect(sel.find(xpath="//h1")).to_have_text("Demo shop")
    sel.expect(sel.find("Demo shop", exact=True)).to_be_visible()
    sel.expect(sel.find(role="heading", name="Demo shop")).to_have_count(1)
    sel.expect(sel.find(text="Welcome back")).to_be_hidden()
    assert sel.find(css="main").find(role="link").get_attribute("href") == "/about.html"


def test_legacy_dict_locators_still_work(sel: SeleniumUI, site_url: str) -> None:
    sel.open(f"{site_url}/index.html")
    sel.find({"locatorvalue": "email", "by": "By.ID"}).fill("old@example.com")
    sel.expect(sel.find({"locatorvalue": "email", "by": "By.NAME"})).to_have_value(
        "old@example.com"
    )
    sel.find({"locatorvalue": "About us", "by": "By.LINK_TEXT"}).click()
    sel.expect(sel.find(role="heading", name="About us")).to_be_visible()


def test_a_missing_element_fails_quickly_and_clearly(sel: SeleniumUI, site_url: str) -> None:
    sel.open(f"{site_url}/index.html")
    with pytest.raises(ElementError, match=r"within 0\.5 s: nothing matched"):
        sel.find(role="button", name="Check out").click(timeout=0.5)


def test_the_nfr_check_reads_the_same_page_the_same_way(site_url: str) -> None:
    _need_chrome()
    clean = {c.name: c.status for c in check_urls([f"{site_url}/index.html"], selenium=_CHROME)}
    assert clean["performance"] is Status.PASSED
    assert clean["accessibility"] is Status.PASSED
    assert clean["reliability"] is Status.PASSED
    assert clean["security"] is Status.WARNED
    assert clean["observability"] is Status.WARNED
    broken = {c.name: c for c in check_urls([f"{site_url}/broken.html"], selenium=_CHROME)}
    assert broken["accessibility"].findings[0].rule == "image-alt"
    assert {f.rule for f in broken["reliability"].findings} == {"console-error", "http-error"}


def test_the_visual_check_on_selenium(tmp_path: Path, site_url: str) -> None:
    from prodigyqa.config import VisualConfig
    from prodigyqa.visual import PageShots

    _need_chrome()
    url = f"{site_url}/index.html"
    for update in (True, False):
        shots = PageShots(VisualConfig(), tmp_path, update=update)
        results = check_urls([url], selenium=_CHROME, shots=shots)
        assert next(c for c in results if c.name == "visual").status is Status.PASSED


def test_downloads_on_selenium(tmp_path: Path, site_url: str) -> None:
    from prodigyqa.data import assert_same

    _need_chrome()
    downloads = tmp_path / "downloads"
    driver = start_driver(SeleniumConfig(), downloads=downloads)
    try:
        sel = SeleniumUI(driver, timeout_s=5, downloads=downloads)
        sel.open(f"{site_url}/files.html")
        invoice = sel.download(sel.find(role="link", name="Download invoice"))
        invoice.expect_type("pdf").expect_pages(2).expect_text("Total 99.50", page=1)
        export = sel.download(sel.find(role="link", name="Export orders"))
        assert_same(Path(__file__).parent / "site/files/orders.csv", export, key="order_id")
        report = sel.download(sel.find(role="button", name="Build report"))
        report.expect_name("report.csv").expect_text("north,10")
    finally:
        driver.quit()

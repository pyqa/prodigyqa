"""Watching and faking network calls in a real browser, on both backends."""

from __future__ import annotations

import faulthandler
import logging
import os
from collections.abc import Iterator
from typing import Any

import pytest

from prodigyqa.ui import UI
from prodigyqa.ui.selenium import SeleniumUI


@pytest.fixture(autouse=True)
def _no_hang(request: pytest.FixtureRequest) -> Iterator[None]:
    """A test stuck in the browser prints every thread's stack and ends the run."""
    capture = request.config.pluginmanager.getplugin("capturemanager")
    with capture.global_and_fixture_disabled():
        stderr = os.dup(2)
    faulthandler.dump_traceback_later(60, exit=True, file=stderr)
    yield
    faulthandler.cancel_dump_traceback_later()
    os.close(stderr)


@pytest.fixture(params=["playwright", "selenium"])
def page_ui(request: pytest.FixtureRequest) -> Iterator[Any]:
    """The ``ui`` fixture on Playwright, or a SeleniumUI on headless Chrome."""
    if request.param == "playwright":
        yield request.getfixturevalue("ui")
        return
    from prodigyqa.config import SeleniumConfig
    from prodigyqa.ui.selenium import start_driver
    from tests.browser.test_selenium_browser import _need_chrome

    _need_chrome()
    request.getfixturevalue("caplog").set_level(logging.DEBUG, logger="selenium")
    driver = start_driver(SeleniumConfig())
    driver.set_page_load_timeout(15)
    try:
        yield SeleniumUI(driver, timeout_s=10)
    finally:
        driver.quit()


def test_records_the_calls_the_page_makes(page_ui: Any, site_url: str) -> None:
    network = page_ui.network
    page_ui.open(f"{site_url}/network.html")
    page_ui.expect(page_ui.find(text="2 items")).to_be_visible()
    [items] = network.calls("/api/items.json")
    assert (items.method, items.status, items.faked) == ("GET", 200, False)
    assert network.failed() == []


def test_a_fake_answer_reaches_the_page(page_ui: Any, site_url: str) -> None:
    fake = page_ui.network.fake("/api/items.json", json=[{"id": 9, "name": "Stapler"}])
    page_ui.open(f"{site_url}/network.html")
    page_ui.expect(page_ui.find(text="Stapler")).to_be_visible()
    page_ui.expect(page_ui.find(text="1 items")).to_be_visible()
    assert fake.used == 1


def test_a_slow_failing_api_shows_loading_then_an_error(page_ui: Any, site_url: str) -> None:
    page_ui.network.fake("/api/items.json", status=503, delay=2)
    page_ui.open(f"{site_url}/network.html")
    page_ui.expect(page_ui.find(text="Loading")).to_be_visible()
    page_ui.expect(page_ui.find(text="Try again later")).to_be_visible()
    [call] = page_ui.network.calls("/api/items.json")
    assert (call.status, call.faked) == (503, True)


def test_a_dropped_connection_shows_an_error(page_ui: Any, site_url: str) -> None:
    page_ui.network.fake("/api/items.json", fail=True)
    page_ui.open(f"{site_url}/network.html")
    page_ui.expect(page_ui.find(text="Try again later")).to_be_visible()
    [call] = page_ui.network.failed()
    assert call.error == "failed"


def test_expect_catches_the_call_a_click_sends(page_ui: Any, site_url: str) -> None:
    page_ui.network.fake("/api/items.json", method="POST", status=201, json={"id": 3})
    page_ui.open(f"{site_url}/network.html")
    page_ui.expect(page_ui.find(text="2 items")).to_be_visible()
    with page_ui.network.expect("/api/items.json", method="POST") as saved:
        page_ui.find(role="button", name="Save").click()
    assert (saved.value.status, saved.value.faked) == (201, True)
    page_ui.expect(page_ui.find(text="Saved")).to_be_visible()
    if isinstance(page_ui, UI):
        assert saved.value.json() == {"name": "Pad"}

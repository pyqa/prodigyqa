"""Signing in once per run in a real browser, on both backends."""

from __future__ import annotations

import base64
from typing import Any

import pytest

from prodigyqa.auth import restore_selenium_state, selenium_state, sign_in, totp
from prodigyqa.ui import UI

SITE: dict[str, str] = {}
SIGNED_IN: list[str] = []


@pytest.fixture(autouse=True)
def site(site_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    SITE["url"] = site_url
    monkeypatch.setenv("SITE_TOTP_SECRET", base64.b32encode(b"browser test key").decode())
    monkeypatch.setenv("GRID_TOTP_SECRET", base64.b32encode(b"another test key").decode())


@sign_in("site_user")
def site_user(ui: Any) -> None:
    ui.open(f"{SITE['url']}/login.html")
    ui.find(label="Email").fill("tester@shop.example")
    ui.find(label="Password").fill("not-a-real-password")
    ui.find(label="Code").fill(totp("SITE_TOTP_SECRET", fresh_for=0))
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Signed in as tester@shop.example")).to_be_visible()
    SIGNED_IN.append("site_user")


@pytest.mark.signed_in("site_user")
def test_starts_signed_in(ui: UI) -> None:
    ui.open(f"{SITE['url']}/account.html")
    ui.expect(ui.find(text="Signed in as tester@shop.example")).to_be_visible()
    assert len(SIGNED_IN) <= 1


@pytest.mark.signed_in("site_user")
def test_signs_in_only_once(ui: UI) -> None:
    ui.open(f"{SITE['url']}/account.html")
    ui.expect(ui.find(text="Signed in as tester@shop.example")).to_be_visible()
    assert len(SIGNED_IN) <= 1


def test_tests_without_the_marker_start_signed_out(ui: UI) -> None:
    ui.open(f"{SITE['url']}/account.html")
    ui.expect(ui.find(text="Signed out")).to_be_visible()


def test_a_selenium_session_moves_to_a_new_browser() -> None:
    from prodigyqa.config import SeleniumConfig
    from prodigyqa.ui.selenium import SeleniumUI, start_driver
    from tests.browser.test_selenium_browser import _need_chrome

    _need_chrome()
    first = start_driver(SeleniumConfig())
    try:
        ui = SeleniumUI(first, timeout_s=5)
        ui.open(f"{SITE['url']}/login.html")
        ui.find(label="Email").fill("tester@shop.example")
        ui.find(label="Password").fill("not-a-real-password")
        ui.find(label="Code").fill(totp("GRID_TOTP_SECRET", fresh_for=0))
        ui.find(role="button", name="Sign in").click()
        ui.expect(ui.find(text="Signed in as tester@shop.example")).to_be_visible()
        state = selenium_state(first)
    finally:
        first.quit()
    assert [c["name"] for c in state["cookies"]] == ["session"]
    second = start_driver(SeleniumConfig())
    try:
        restore_selenium_state(second, state)
        ui = SeleniumUI(second, timeout_s=5)
        ui.open(f"{SITE['url']}/account.html")
        ui.expect(ui.find(text="Signed in as tester@shop.example")).to_be_visible()
    finally:
        second.quit()

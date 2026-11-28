"""The NFR check against real pages, in a real browser."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from prodigyqa.nfr.browse import check_urls
from prodigyqa.results import Status
from tests.browser.conftest import BROWSERS_PATH


def _by_name(url: str) -> dict[str, Status]:
    return {c.name: c.status for c in check_urls([url])}


def test_a_clean_local_page_passes_the_gates(site_url: str) -> None:
    statuses = _by_name(f"{site_url}/index.html")
    assert statuses["performance"] is Status.PASSED
    assert statuses["accessibility"] is Status.PASSED
    assert statuses["reliability"] is Status.PASSED
    # The test server sends no security headers, so that check warns.
    assert statuses["security"] is Status.WARNED
    # Nor a request id, so a failure couldn't be found in its logs.
    assert statuses["observability"] is Status.WARNED
    assert statuses["ai-cost"] is Status.PASSED


def test_a_broken_page_fails_with_findings(site_url: str) -> None:
    results = {c.name: c for c in check_urls([f"{site_url}/broken.html"])}
    assert results["accessibility"].status is Status.FAILED
    assert results["accessibility"].findings[0].rule == "image-alt"
    reliability = results["reliability"]
    assert reliability.status is Status.WARNED
    assert {f.rule for f in reliability.findings} == {"console-error", "http-error"}


def test_an_unreachable_page_fails_instead_of_crashing() -> None:
    [result] = check_urls(["http://127.0.0.1:9/"], timeout_s=5)
    assert result.name == "page loads"
    assert result.status is Status.FAILED


def test_qa_nfr_checks_every_page_the_ui_fixture_opens(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, site_url: str
) -> None:
    monkeypatch.delenv("PYTEST_ADDOPTS")  # a subprocess run can load pytest-playwright
    # pytester gives the run its own HOME, so point it at the installed browsers.
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", BROWSERS_PATH)
    monkeypatch.setenv("SITE_URL", site_url)
    pytester.makepyfile(
        """
        import os

        def test_visits(ui):
            ui.open(os.environ["SITE_URL"] + "/broken.html")
        """
    )
    result = pytester.runpytest_subprocess("--qa-nfr", "--qa-report=out")
    assert result.ret == pytest.ExitCode.TESTS_FAILED  # the page fails accessibility
    data = json.loads(Path(pytester.path, "out", "results.json").read_text("utf-8"))
    names = {c["name"]: c["status"] for c in data["checks"]}
    assert names["test_qa_nfr_checks_every_page_the_ui_fixture_opens.py::test_visits"] == "passed"
    assert names["accessibility"] == "failed"

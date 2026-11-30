"""Downloads in a real browser, on both backends: the click, the wait, the saved file."""

from __future__ import annotations

from pathlib import Path

from prodigyqa.data import assert_same
from prodigyqa.ui import UI

GOLDEN = Path(__file__).parent / "site" / "files" / "orders.csv"


def test_download_a_pdf_and_read_it(ui: UI, site_url: str) -> None:
    ui.open(f"{site_url}/files.html")
    invoice = ui.download(ui.find(role="link", name="Download invoice"))
    invoice.expect_name("invoice-1042.pdf").expect_type("pdf").expect_pages(2)
    invoice.expect_text("Total 99.50", page=1).expect_text("Thank you", page=2)


def test_download_an_export_and_compare_it(ui: UI, site_url: str) -> None:
    ui.open(f"{site_url}/files.html")
    export = ui.download(ui.find(role="link", name="Export orders"))
    export.expect_name("orders-*.csv").expect_type("csv")
    assert_same(GOLDEN, export, key="order_id")


def test_download_a_file_the_page_builds(ui: UI, site_url: str) -> None:
    ui.open(f"{site_url}/files.html")
    report = ui.download(lambda: ui.find(role="button", name="Build report").click())
    report.expect_name("report.csv").expect_text("north,10")

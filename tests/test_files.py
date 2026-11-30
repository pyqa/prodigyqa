from __future__ import annotations

import builtins
import json
import re
import sys
import types
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from prodigyqa.data import assert_same
from prodigyqa.files import File, FileError, detect_kind
from prodigyqa.ui import UI
from prodigyqa.ui.downloads import (
    DownloadError,
    finished,
    folder,
    playwright_download,
    start,
    unique,
    wait_for_new,
)
from prodigyqa.ui.selenium import SeleniumUI, _save_downloads
from tests.pdfs import make_pdf


@pytest.fixture
def invoice(tmp_path: Path) -> File:
    path = tmp_path / "invoice-1042.pdf"
    path.write_bytes(make_pdf([["Invoice 1042", "Total", "99.50"], ["Thank you (really)"]]))
    return File(path)


def _write(path: Path, data: bytes | str) -> Path:
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


# What a file really is


@pytest.mark.parametrize(
    ("name", "data", "kind"),
    [
        ("a.png", b"\x89PNG\r\n\x1a\n rest", "png"),
        ("a.jpg", b"\xff\xd8\xff\xe0 rest", "jpeg"),
        ("a.gif", b"GIF89a rest", "gif"),
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBPVP8 ", "webp"),
        ("a.gz", b"\x1f\x8b\x08 rest", "gzip"),
        ("a.bin", b"\x00\x01\x02\xff\xfe\xfd" * 20, "binary"),
        ("a.txt", "hello\x00there", "binary"),
        ("a.csv", "id,total\n1,9.5\n", "csv"),
        ("a.tsv", "id\ttotal\n", "csv"),
        ("a.json", '{"a": 1}', "json"),
        ("data", '[{"a": 1}]', "json"),
        ("data.txt", "{not json", "text"),
        ("a.jsonl", '{"a": 1}\n{"a": 2}\n', "jsonl"),
        ("a.html", "<!DOCTYPE html><html><body>hi</body></html>", "html"),
        ("report.pdf", "\n  <html><head><title>Sign in</title></head></html>", "html"),
        ("a.svg", '<?xml version="1.0"?><svg xmlns="x"></svg>', "svg"),
        ("a.xml", '<?xml version="1.0"?><orders/>', "xml"),
        ("b.xml", "<orders/>", "xml"),
        ("notes.md", "# Notes", "text"),
        ("empty.csv", b"", "empty"),
        ("a.pdf", b"%PDF-1.4 rest", "pdf"),
        ("bad.zip", b"PK\x03\x04 not really a zip", "binary"),
    ],
)
def test_detect_kind(tmp_path: Path, name: str, data: bytes | str, kind: str) -> None:
    assert detect_kind(_write(tmp_path / name, data)) == kind


def test_detect_kind_ignores_a_character_cut_off_at_the_end_of_the_sniff(tmp_path: Path) -> None:
    text = ("a" * 4095 + "é").encode()  # é is two bytes: the sniff ends between them
    assert detect_kind(_write(tmp_path / "long.txt", text)) == "text"


def _zip(path: Path, names: list[str], *, office: bool = False) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        if office:
            archive.writestr("[Content_Types].xml", "<Types/>")
        for name in names:
            archive.writestr(name, "x")
    return path


def test_detect_kind_tells_office_files_from_plain_zips(tmp_path: Path) -> None:
    assert detect_kind(_zip(tmp_path / "a.xlsx", ["xl/workbook.xml"], office=True)) == "xlsx"
    assert detect_kind(_zip(tmp_path / "a.docx", ["word/document.xml"], office=True)) == "docx"
    assert detect_kind(_zip(tmp_path / "a.pptx", ["ppt/slides/1.xml"], office=True)) == "pptx"
    assert detect_kind(_zip(tmp_path / "a.zip", ["invoices/1.pdf"])) == "zip"


# File basics


def test_file_is_path_like_and_reports_its_name_and_size(invoice: File) -> None:
    assert Path(invoice) == invoice.path
    assert invoice.name == "invoice-1042.pdf"
    assert invoice.size == invoice.path.stat().st_size
    assert repr(invoice) == f"File({str(invoice.path)!r})"


def test_a_missing_file_says_the_download_may_not_have_finished(tmp_path: Path) -> None:
    with pytest.raises(FileError, match=r"doesn't exist. Check that the download"):
        File(tmp_path / "nope.csv").expect_type("csv")


# Names


def test_expect_name_takes_a_glob_or_a_regex(invoice: File) -> None:
    invoice.expect_name("invoice-*.pdf").expect_name(re.compile(r"\d{4}\.pdf$"))
    with pytest.raises(AssertionError, match=r"called 'invoice-1042.pdf', which doesn't match"):
        invoice.expect_name("orders-*.csv")
    with pytest.raises(AssertionError, match="doesn't match"):
        invoice.expect_name(re.compile(r"^\d+$"))


# Types


def test_expect_type_reads_the_content_not_the_name(invoice: File, tmp_path: Path) -> None:
    invoice.expect_type("pdf").expect_type(".PDF")
    page = File(_write(tmp_path / "report.pdf", "<!doctype html><html>Please sign in</html>"))
    with pytest.raises(AssertionError) as caught:
        page.expect_type("pdf")
    message = str(caught.value)
    assert "report.pdf is an HTML file, not a PDF." in message
    assert "error or sign-in page" in message
    assert "Please sign in" in message


def test_expect_type_explains_an_empty_file(tmp_path: Path) -> None:
    with pytest.raises(AssertionError, match="It is empty: the download may have been cut off"):
        File(_write(tmp_path / "orders.csv", b"")).expect_type("csv")


def test_expect_type_accepts_family_names(tmp_path: Path) -> None:
    File(_write(tmp_path / "a.csv", "a,b\n1,2\n")).expect_type("tsv").expect_type("text")
    File(_write(tmp_path / "a.jpg", b"\xff\xd8\xff rest")).expect_type("jpg")
    File(_zip(tmp_path / "a.xlsx", ["xl/w.xml"], office=True)).expect_type("zip").expect_type(
        "xlsm"
    )
    with pytest.raises(AssertionError, match="is a zip file, not an xlsx"):
        File(_zip(tmp_path / "b.xlsx", ["data.bin"])).expect_type("xlsx")


# Size


def test_expect_size(invoice: File) -> None:
    invoice.expect_size(min=100, max=10_000)
    with pytest.raises(AssertionError, match="smaller than the 1,000,000 expected"):
        invoice.expect_size(min=1_000_000)
    with pytest.raises(AssertionError, match="larger than the 10 allowed"):
        invoice.expect_size(max=10)


# PDF text and pages


def test_pdf_pages_and_text(invoice: File) -> None:
    assert invoice.pages == ["Invoice 1042\nTotal\n99.50", "Thank you (really)"]
    assert "Thank you" in invoice.text
    invoice.expect_pages(2)
    with pytest.raises(AssertionError, match="has 2 page"):
        invoice.expect_pages(3)


def test_expect_text_matches_across_line_breaks(invoice: File) -> None:
    invoice.expect_text("Total 99.50", "Invoice   1042")
    invoice.expect_text(re.compile(r"Total\s+\d+\.\d{2}"))
    invoice.expect_text("Thank you", page=2)


def test_expect_text_names_what_is_missing_and_shows_the_text(invoice: File) -> None:
    with pytest.raises(AssertionError) as caught:
        invoice.expect_text("Invoice 1042", "Total 12.00", re.compile("VAT"))
    message = str(caught.value)
    assert "invoice-1042.pdf doesn't contain 'Total 12.00', /VAT/." in message
    assert "It reads: 'Invoice 1042 Total 99.50" in message


def test_expect_text_on_one_page(invoice: File) -> None:
    with pytest.raises(AssertionError, match=r"page 2 of invoice-1042.pdf doesn't contain"):
        invoice.expect_text("Total", page=2)
    with pytest.raises(AssertionError, match="so there is no page 3"):
        invoice.expect_text("Total", page=3)


def test_expect_no_text(invoice: File, tmp_path: Path) -> None:
    invoice.expect_no_text("NaN", re.compile("undefined"))
    with pytest.raises(AssertionError, match=r"contains 'Total 99.50', which it shouldn't"):
        invoice.expect_no_text("Total 99.50")
    with pytest.raises(AssertionError, match="page 1 of"):
        invoice.expect_no_text("Invoice", page=1)
    export = File(_write(tmp_path / "out.csv", "id,total\n1,NaN\n"))
    with pytest.raises(AssertionError, match="contains 'NaN'"):
        export.expect_no_text("NaN")


def test_long_text_is_cut_short_in_messages(tmp_path: Path) -> None:
    file = File(_write(tmp_path / "long.txt", "word " * 200))
    with pytest.raises(AssertionError, match=r"\.\.\.'$"):
        file.expect_text("missing")


def test_pages_on_a_file_that_is_not_a_pdf(tmp_path: Path) -> None:
    file = File(_write(tmp_path / "a.csv", "id\n1\n"))
    assert file.pages == ["id\n1\n"]
    with pytest.raises(AssertionError, match="is a CSV file, so it has no pages to count"):
        file.expect_pages(1)


def test_a_broken_pdf_says_so(tmp_path: Path) -> None:
    file = File(_write(tmp_path / "broken.pdf", b"%PDF-1.4\nthis is not a pdf at all"))
    with pytest.raises(FileError, match=r"broken.pdf is not a readable PDF"):
        _ = file.text


def test_a_locked_pdf_says_so(tmp_path: Path) -> None:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.encrypt("open sesame")
    path = tmp_path / "locked.pdf"
    with path.open("wb") as out:
        writer.write(out)
    with pytest.raises(FileError, match="password-protected PDF"):
        _ = File(path).text


def test_reading_a_pdf_without_the_pdf_extra(
    invoice: File, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_import = builtins.__import__

    def no_pypdf(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pypdf":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pypdf)
    with pytest.raises(FileError, match=r"pip install 'prodigyqa\[pdf\]'"):
        _ = invoice.text


# Other files' text


def test_text_of_json_html_and_csv(tmp_path: Path) -> None:
    File(_write(tmp_path / "a.json", json.dumps({"order": 1042}))).expect_text('"order": 1042')
    File(_write(tmp_path / "a.html", "<html><p>Thanks!</p></html>")).expect_text("Thanks!")
    File(_write(tmp_path / "a.csv", "﻿id,total\n1,9.5\n")).expect_text("id,total")


def test_text_of_an_excel_file(tmp_path: Path) -> None:
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Orders"
    sheet.append(["order_id", "total"])
    sheet.append([1042, 99.5])
    sheet.append([None, None])
    path = tmp_path / "orders.xlsx"
    book.save(path)
    File(path).expect_type("xlsx").expect_text("Orders", "order_id total", "1042 99.5")


def test_excel_text_without_the_excel_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _zip(tmp_path / "a.xlsx", ["xl/workbook.xml"], office=True)
    real_import = builtins.__import__

    def no_openpyxl(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "openpyxl":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_openpyxl)
    with pytest.raises(FileError, match=r"prodigyqa\[excel\]"):
        _ = File(path).text


def test_files_without_text_say_what_to_check_instead(tmp_path: Path) -> None:
    with pytest.raises(FileError, match="is a PNG file, which has no text to check"):
        File(_write(tmp_path / "a.png", b"\x89PNG\r\n\x1a\n")).expect_text("x")


# Zip contents


def test_expect_files_in_a_zip(tmp_path: Path, invoice: File) -> None:
    archive = File(_zip(tmp_path / "export.zip", ["invoices/1.pdf", "invoices/2.pdf", "a.csv"]))
    archive.expect_files("invoices/*.pdf", "*.csv")
    with pytest.raises(AssertionError, match=r"no file matching summary.txt. It holds: invoices"):
        archive.expect_files("summary.txt")
    with pytest.raises(AssertionError, match="is a PDF file, not a zip"):
        invoice.expect_files("*")


def test_a_big_zip_listing_is_cut_short(tmp_path: Path) -> None:
    archive = File(_zip(tmp_path / "big.zip", [f"f{i}.txt" for i in range(30)]))
    with pytest.raises(AssertionError, match=r"\.\.\.$"):
        archive.expect_files("missing")


# assert_same takes a File


def test_assert_same_compares_a_downloaded_file(tmp_path: Path) -> None:
    golden = _write(tmp_path / "golden.csv", "id,total\n1,9.5\n")
    export = File(_write(tmp_path / "export.csv", "id,total\n1,9.50\n"))
    assert_same(golden, export, key="id")
    changed = File(_write(tmp_path / "changed.csv", "id,total\n1,9.6\n"))
    with pytest.raises(AssertionError, match=r"changed.csv differs"):
        assert_same(golden, changed, key="id")


# Download helpers


def test_start_clicks_an_element_or_calls_a_function() -> None:
    seen: list[str] = []

    class Link:
        def click(self) -> None:
            seen.append("click")

    start(Link())
    start(lambda: seen.append("call"))
    assert seen == ["click", "call"]
    with pytest.raises(TypeError, match="needs an element to click or a function"):
        start(42)  # type: ignore[arg-type]


def test_folder_and_unique_names(tmp_path: Path) -> None:
    made = folder(None)
    assert made.is_dir()
    made.rmdir()
    target = folder(tmp_path / "downloads")
    assert target.is_dir()
    first = unique(target, "../../etc/report.pdf")
    assert first == target / "report.pdf"
    first.write_text("x")
    assert unique(target, "report.pdf") == target / "report (2).pdf"
    (target / "report (2).pdf").write_text("x")
    assert unique(target, "report.pdf") == target / "report (3).pdf"
    assert unique(target, "") == target / "download"


def test_finished_knows_the_browsers_partial_files() -> None:
    assert finished({"a.pdf", "b.csv"})
    assert not finished({"a.pdf", "Unconfirmed 1.crdownload"})
    assert not finished({"a.pdf.part"})


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _listing(*frames: dict[str, int]) -> Callable[[], dict[str, int]]:
    remaining = list(frames)

    def listing() -> dict[str, int]:
        return remaining.pop(0) if len(remaining) > 1 else remaining[0]

    return listing


def test_wait_for_new_waits_until_the_file_stops_growing() -> None:
    clock = _Clock()
    listing = _listing(
        {"old.pdf": 1},
        {"old.pdf": 1, "x.crdownload": 10},
        {"old.pdf": 1, "report.pdf": 10},
        {"old.pdf": 1, "report.pdf": 20},
        {"old.pdf": 1, "report.pdf": 20},
    )
    name = wait_for_new(listing, {"old.pdf"}, 5, clock=clock, sleep=clock.sleep)
    assert name == "report.pdf"


def test_wait_for_new_times_out_when_nothing_starts() -> None:
    clock = _Clock()
    with pytest.raises(DownloadError, match="No download started within 1s"):
        wait_for_new(lambda: {}, set(), 1, clock=clock, sleep=clock.sleep)


def test_wait_for_new_times_out_when_the_download_never_finishes() -> None:
    clock = _Clock()
    with pytest.raises(DownloadError, match=r"download of big.zip.part didn't finish within 1s"):
        wait_for_new(lambda: {"big.zip.part": 5}, set(), 1, clock=clock, sleep=clock.sleep)


# Playwright downloads, with a stand-in page


@pytest.fixture(autouse=True)
def playwright_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for Playwright's errors where the browser extra isn't installed."""
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        api = types.ModuleType("playwright.sync_api")
        api.TimeoutError = type("TimeoutError", (Exception,), {})  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
        monkeypatch.setitem(sys.modules, "playwright.sync_api", api)


class _Download:
    def __init__(self, name: str, data: bytes, failure: str | None = None) -> None:
        self.suggested_filename = name
        self._data = data
        self._failure = failure

    def failure(self) -> str | None:
        return self._failure

    def save_as(self, path: Path) -> None:
        Path(path).write_bytes(self._data)


class _Info:
    def __init__(self, download: _Download) -> None:
        self.value = download


class _Page:
    def __init__(self, download: _Download | None) -> None:
        self.download = download
        self.timeouts: list[float] = []

    @contextmanager
    def expect_download(self, timeout: float) -> Iterator[_Info]:
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        self.timeouts.append(timeout)
        if self.download is None:
            raise PlaywrightTimeoutError("timed out")
        yield _Info(self.download)


def test_playwright_download_saves_the_file(tmp_path: Path) -> None:
    clicked: list[bool] = []
    page = _Page(_Download("invoice.pdf", make_pdf([["Invoice 7"]])))
    ui = UI(page, downloads=tmp_path / "downloads")  # type: ignore[arg-type]
    file = ui.download(lambda: clicked.append(True), timeout=5)
    assert clicked == [True]
    assert page.timeouts == [5000]
    assert file.path == tmp_path / "downloads" / "invoice.pdf"
    file.expect_type("pdf").expect_text("Invoice 7")


def test_playwright_download_says_when_nothing_starts(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="No download started within 30s"):
        playwright_download(_Page(None), lambda: None, tmp_path, None)  # type: ignore[arg-type]


def test_playwright_download_says_when_it_fails(tmp_path: Path) -> None:
    page = _Page(_Download("big.zip", b"", failure="net::ERR_FAILED"))
    with pytest.raises(DownloadError, match=r"download of big.zip failed: net::ERR_FAILED"):
        playwright_download(page, lambda: None, tmp_path, 1)  # type: ignore[arg-type]


# Selenium downloads, with a stand-in driver


class _Driver:
    def __init__(self, capabilities: dict[str, Any] | None = None) -> None:
        self.capabilities = capabilities or {}
        self.grid: list[str] = []
        self.fetched: list[tuple[str, str]] = []

    def get_downloadable_files(self) -> list[str]:
        return list(self.grid)

    def download_file(self, name: str, target: str) -> None:
        self.fetched.append((name, target))
        Path(target, name).write_text("id\n1\n")


def test_selenium_download_waits_for_the_file_in_the_folder(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    (downloads / "old.csv").write_text("x")
    ui = SeleniumUI(_Driver(), downloads=downloads)  # type: ignore[arg-type]

    def export() -> None:
        (downloads / "orders.csv").write_text("id,total\n1,9.5\n")

    file = ui.download(export, timeout=5)
    assert file.path == downloads / "orders.csv"
    file.expect_type("csv")


def test_selenium_download_fetches_the_file_from_the_grid(tmp_path: Path) -> None:
    driver = _Driver({"se:downloadsEnabled": True})
    driver.grid = ["old.csv"]
    ui = SeleniumUI(driver, downloads=tmp_path / "downloads")  # type: ignore[arg-type]
    file = ui.download(lambda: driver.grid.append("orders.csv"), timeout=5)
    assert driver.fetched == [("orders.csv", str(tmp_path / "downloads"))]
    file.expect_text("id")


def test_selenium_download_needs_a_download_folder() -> None:
    ui = SeleniumUI(_Driver())  # type: ignore[arg-type]
    with pytest.raises(DownloadError, match="wasn't started with a download folder"):
        ui.download(lambda: None)


class _ChromeOptions:
    def __init__(self) -> None:
        self.experimental: dict[str, Any] = {}

    def add_experimental_option(self, name: str, value: Any) -> None:
        self.experimental[name] = value


class _FirefoxOptions:
    def __init__(self) -> None:
        self.preferences: dict[str, Any] = {}

    def set_preference(self, name: str, value: Any) -> None:
        self.preferences[name] = value


def test_downloads_are_saved_without_asking(tmp_path: Path) -> None:
    chrome = _ChromeOptions()
    _save_downloads(chrome, "chrome", tmp_path)
    prefs = chrome.experimental["prefs"]
    assert prefs["download.default_directory"] == str(tmp_path)
    assert prefs["plugins.always_open_pdf_externally"] is True
    firefox = _FirefoxOptions()
    _save_downloads(firefox, "firefox", tmp_path)
    assert firefox.preferences["browser.download.dir"] == str(tmp_path)
    assert firefox.preferences["pdfjs.disabled"] is True
    assert "application/pdf" in firefox.preferences["browser.helperApps.neverAsk.saveToDisk"]

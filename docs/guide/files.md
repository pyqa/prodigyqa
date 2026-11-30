---
title: "Testing file downloads and PDFs in Python"
description: "Test file downloads and exports with pytest on Playwright or Selenium: catch the download, check its real type, read PDF and Excel text, and compare CSVs."
---

# Downloads and files

An export button that hands back an error page called `report.pdf` passes
most tests. prodigyqa catches the download, checks what the file really is,
reads its text and compares its data, on Playwright and on Selenium.

## Catch a download

`ui.download()` clicks what starts the download, waits until the browser has
saved the whole file, and gives it back as a `File`:

```python
def test_invoice(ui):
    ui.open("https://shop.example/orders/1042")
    invoice = ui.download(ui.find(role="link", name="Download invoice"))
    invoice.expect_type("pdf").expect_pages(1).expect_text("Total 99.50")
```

Give it an element to click, or any function when starting the download takes
more than a click: `ui.download(lambda: ui.find(label="Format").select_option("CSV"))`.
It waits 30 seconds by default; pass `timeout=` for slow exports.

Each test saves its downloads in its own temporary folder, so tests running in
parallel never pick up each other's files. A file that already has the same
name gets ` (2)` added, as browsers do.

On Selenium the `ui` fixture sets the browser up to save every download,
PDFs included, without asking. On a Selenium Grid, the Grid keeps the file and
`ui.download()` fetches it once it is complete.

## Check a file

`File` works on any file, downloaded or written by your code. Every check
returns the file, so they chain, and fails with what it found:

| Check | Passes when |
| --- | --- |
| `expect_name("orders-*.csv")` | The name matches a glob, or a regex from `re.compile()`. |
| `expect_type("pdf")` | The content really is that type: `pdf`, `csv`, `json`, `xlsx`, `docx`, `zip`, `html`, `png`... It reads the first bytes, not the name. |
| `expect_size(min=1_000, max=5_000_000)` | The size in bytes is in range. |
| `expect_pages(2)` | A PDF has that many pages. |
| `expect_text("Total 99.50", page=1)` | The text contains every string (or `re.compile()` pattern), on one page if you give `page`. |
| `expect_no_text("NaN", "undefined")` | The text contains none of them. |
| `expect_files("invoices/*.pdf")` | A zip holds a file matching each glob. |

When a file isn't what its name says, the message says what it is instead:

```text
AssertionError: report.pdf is an HTML file, not a PDF. The server probably
sent an error or sign-in page instead of the file. It starts: 'Session expired...'
```

Text checks match whatever the line breaks and spaces are, because PDFs keep
words where they are drawn, not where a sentence runs: `"Total 99.50"` finds
`Total` and `99.50` on two lines. `file.text` and `file.pages` give you the
text itself.

Text comes from PDF (needs `pip install 'prodigyqa[pdf]'`), Excel (needs
`prodigyqa[excel]`), and CSV, JSON, HTML, XML and other text files. A
password-protected PDF can't be read, and the message says so.

## Compare an export with approved data

A `File` is path-like, so [`assert_same()`](data.md) compares it row by row,
whatever the format:

```python
from prodigyqa.data import assert_same


def test_orders_export(ui):
    ui.open("https://shop.example/orders")
    export = ui.download(ui.find(role="button", name="Export CSV"))
    export.expect_name("orders-*.csv")
    assert_same("tests/golden/orders.csv", export, key="order_id", ignore=["exported_at"])
```

Why it works this way: [ADR 0023](../adr/0023-file-checks.md).

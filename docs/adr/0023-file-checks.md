# 0023. Check downloads by their content, and read PDFs with pypdf

- Status: Accepted
- Date: 2026-11-30

## Context

Exports and documents are a common output of the apps prodigyqa tests:
invoices, statements, CSV and Excel exports. 1.x compared files that already
existed (`FilesCompare`, now `assert_same()`, ADR 0016) but could not catch a
download in the browser, and 2.0 had no way to read a PDF.

The usual failure is not a wrong number but a wrong file: an expired session
or a server error returns an HTML page, the browser saves it under the name
the link promised, and a test that only checks the file exists passes.

Waiting for a download differs by backend. Playwright reports each download
and lets the test save it (`page.expect_download()`). Selenium has no download
event that works the same in every browser; Chrome, Edge and Firefox save to a
folder set in their preferences, and Selenium Grid 4 keeps files on the node
and serves them through `get_downloadable_files()` and `download_file()`.

For PDF text we looked at (2026-11-30): pypdf (pure Python, BSD-3-Clause,
released monthly, 7.2 current), pdfminer.six (pure Python, slower, more
layout control), and PyMuPDF (fast, but AGPL, which would bind projects that
ship it). Tests read short documents, so speed matters less than an easy,
permissive install.

## Decision

`prodigyqa.files.File` wraps any file and checks it with chained
`expect_*` methods, like API responses (ADR 0022). Its type comes from the
first bytes, never the name, and a mismatch names what the file really is,
with the start of an HTML page when that is what came back. Text checks
compare with runs of whitespace collapsed, since PDFs don't keep line breaks
where a reader sees them.

`ui.download(trigger)` is on both backends and returns a `File` saved in the
test's own temporary folder. On Playwright it uses `expect_download()`. On
Selenium the `ui` fixture starts the browser with a download folder and
waits until a new file appears and stops growing, with no partial-download
names left; on a Grid it turns on managed downloads and fetches the file.

PDF text comes from pypdf, in a new `pdf` extra. Excel text reuses the
`excel` extra. `File` is path-like, so `assert_same()` compares a download
without any new code.

## Consequences

- A broken download fails on its type, with the cause in the message, before
  any check on its content runs.
- pypdf reads text in the order the PDF draws it. Tables can come out in an
  unexpected order; the checks look for text, not layout. Scanned PDFs have no
  text to read.
- On Selenium, the download folder is per test, so parallel tests never see
  each other's files. A driver started outside the `ui` fixture needs
  `start_driver(settings, downloads=path)` to download.

"""Check a downloaded or exported file: its name, real type, size and text.

Wrap any file in :class:`File` and chain the checks, the same way you check an
API response. Each check raises :class:`AssertionError` with what it found:

.. code-block:: python

    from prodigyqa.files import File


    def test_invoice_pdf():
        File("out/invoice-1042.pdf").expect_type("pdf").expect_pages(1).expect_text("Total 99.50")

In a browser test, ``ui.download(...)`` saves the file and gives you a
:class:`File`. A :class:`File` is path-like, so ``assert_same(golden, file)``
compares an exported CSV, Excel or JSON file row by row.

Text is read from PDF (needs ``prodigyqa[pdf]``), Excel (needs
``prodigyqa[excel]``), and text files such as CSV, JSON, HTML and XML. Text
checks ignore how the text is broken into lines and spaces, because a PDF
rarely keeps them as they looked.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import zipfile
from functools import cached_property
from pathlib import Path
from typing import Self

__all__ = ["PDF_INSTALL_HINT", "File", "FileError", "detect_kind"]

PDF_INSTALL_HINT = "Reading PDF text needs the pdf extra: pip install 'prodigyqa[pdf]'"

_SHOWN = 160
_TEXT_SNIFF = 4096

_ZIP_KINDS = {
    "xl/": "xlsx",
    "word/": "docx",
    "ppt/": "pptx",
}
_SAME_KIND = {
    "jpg": "jpeg",
    "htm": "html",
    "xlsm": "xlsx",
    "ndjson": "jsonl",
    "tsv": "csv",
    "md": "text",
    "txt": "text",
    "log": "text",
}
_UPPER = {"pdf", "csv", "json", "html", "xml", "svg", "png", "gif"}
_TEXT_KINDS = {"text", "csv", "json", "jsonl", "html", "xml", "svg"}


class FileError(AssertionError):
    """A file isn't there, or can't be read. The message says how to fix it."""


def _magic_kind(head: bytes) -> str | None:
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"\x1f\x8b"):
        return "gzip"
    return None


def _zip_kind(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        return "binary"
    for prefix, kind in _ZIP_KINDS.items():
        if "[Content_Types].xml" in names and any(n.startswith(prefix) for n in names):
            return kind
    return "zip"


def _text_kind(text: str, suffix: str) -> str:
    start = text.lstrip("\ufeff \t\r\n")[:200].lower()
    if start.startswith(("<!doctype html", "<html")) or "<html" in start[:100]:
        return "html"
    if start.startswith("<svg") or (start.startswith("<?xml") and "<svg" in start):
        return "svg"
    if start.startswith("<?xml") or (start.startswith("<") and suffix == "xml"):
        return "xml"
    if suffix in ("jsonl", "ndjson"):
        return "jsonl"
    if start[:1] in ("{", "["):
        if suffix == "json":
            return "json"
        try:
            json.loads(text)
        except ValueError:
            pass
        else:
            return "json"
    if suffix in ("csv", "tsv"):
        return "csv"
    return "text"


def detect_kind(path: str | os.PathLike[str]) -> str:
    """What a file really is, from its first bytes, whatever its name says.

    Returns:
        ``pdf``, ``png``, ``jpeg``, ``gif``, ``webp``, ``gzip``, ``xlsx``,
        ``docx``, ``pptx``, ``zip``, ``html``, ``xml``, ``svg``, ``json``,
        ``jsonl``, ``csv``, ``text``, ``empty`` or ``binary``.
    """
    file = Path(path)
    with file.open("rb") as handle:
        head = handle.read(_TEXT_SNIFF)
    if not head:
        return "empty"
    if kind := _magic_kind(head):
        return kind
    if head.startswith(b"PK\x03\x04"):
        return _zip_kind(file)
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(head) - 4:  # not just a character cut at the end of the sniff
            return "binary"
        text = head[: exc.start].decode("utf-8")
    if "\x00" in text:
        return "binary"
    return _text_kind(text, file.suffix.lower().lstrip("."))


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _excerpt(text: str) -> str:
    flat = _normal(text)
    return repr(flat if len(flat) <= _SHOWN else flat[: _SHOWN - 3] + "...")


def _pdf_pages(path: Path) -> list[str]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as exc:
        raise FileError(PDF_INSTALL_HINT) from exc
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            msg = f"{path.name} is a password-protected PDF, so its text can't be read."
            raise FileError(msg)
        return [page.extract_text() or "" for page in reader.pages]
    except PdfReadError as exc:
        msg = f"{path.name} is not a readable PDF: {exc}"
        raise FileError(msg) from exc


def _excel_text(path: Path) -> str:
    try:
        import openpyxl
    except ImportError as exc:
        msg = f"{path.name}: reading Excel needs the excel extra: pip install 'prodigyqa[excel]'"
        raise FileError(msg) from exc
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        lines = []
        for sheet in book.worksheets:
            lines.append(sheet.title)
            for row in sheet.iter_rows(values_only=True):
                cells = [str(c) for c in row if c is not None]
                if cells:
                    lines.append(" ".join(cells))
        return "\n".join(lines)
    finally:
        book.close()


class File:
    """A file to check, such as a download or an export. It is path-like.

    Each ``expect_*`` method returns the file, so checks chain, and raises
    :class:`AssertionError` with what it found when the check fails.

    Args:
        path: Where the file is.
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self._path = Path(path)

    def __fspath__(self) -> str:
        return str(self._path)

    def __repr__(self) -> str:
        return f"File({str(self._path)!r})"

    @property
    def path(self) -> Path:
        """Where the file is."""
        return self._path

    @property
    def name(self) -> str:
        """The file's name, like ``orders-2026-11.csv``."""
        return self._path.name

    def _exists(self) -> Path:
        if not self._path.is_file():
            msg = f"{self._path} doesn't exist. Check that the download or export finished."
            raise FileError(msg)
        return self._path

    @property
    def size(self) -> int:
        """Its size in bytes."""
        return self._exists().stat().st_size

    @cached_property
    def kind(self) -> str:
        """What the file really is, from its content: see :func:`detect_kind`."""
        return detect_kind(self._exists())

    @cached_property
    def pages(self) -> list[str]:
        """The text of each page of a PDF. Any other file is one page."""
        path = self._exists()
        if self.kind == "pdf":
            return _pdf_pages(path)
        return [self._whole_text()]

    @property
    def text(self) -> str:
        """All the text in the file, pages joined by blank lines."""
        return "\n\n".join(self.pages)

    def _whole_text(self) -> str:
        path = self._exists()
        kind = self.kind
        if kind == "xlsx":
            return _excel_text(path)
        if kind in _TEXT_KINDS:
            return path.read_text(encoding="utf-8-sig", errors="replace")
        msg = (
            f"{self.name} is {_a(kind)} file, which has no text to check. "
            "Check its type, size or name instead."
        )
        raise FileError(msg)

    def expect_name(self, pattern: str | re.Pattern[str]) -> Self:
        """The file's name matches ``pattern``: a glob like ``"orders-*.csv"``, or a regex."""
        if isinstance(pattern, re.Pattern):
            ok = pattern.search(self.name) is not None
            shown = pattern.pattern
        else:
            ok = fnmatch.fnmatchcase(self.name, pattern)
            shown = pattern
        if not ok:
            msg = f"The file is called {self.name!r}, which doesn't match {shown!r}."
            raise AssertionError(msg)
        return self

    def expect_type(self, kind: str) -> Self:
        """The file really is ``kind`` (``"pdf"``, ``"csv"``, ``"xlsx"``, ``"zip"`` ...).

        It reads the file's first bytes, not its name, so it catches the usual
        broken download: an error or sign-in page saved as ``report.pdf``.
        """
        wanted = kind.lower().lstrip(".")
        wanted = _SAME_KIND.get(wanted, wanted)
        actual = self.kind
        if actual == wanted or (wanted == "text" and actual in _TEXT_KINDS):
            return self
        if wanted == "zip" and actual in ("xlsx", "docx", "pptx"):
            return self
        msg = f"{self.name} is {_a(actual)} file, not {_a(wanted)}."
        if actual == "html":
            msg += (
                " The server probably sent an error or sign-in page instead of the file. "
                f"It starts: {_excerpt(self._exists().read_text(errors='replace'))}"
            )
        elif actual == "empty":
            msg += " It is empty: the download may have been cut off."
        raise AssertionError(msg)

    def expect_size(self, *, min: int | None = None, max: int | None = None) -> Self:
        """The file's size in bytes is at least ``min`` and at most ``max``."""
        size = self.size
        if min is not None and size < min:
            msg = f"{self.name} is {size:,} bytes, smaller than the {min:,} expected."
            raise AssertionError(msg)
        if max is not None and size > max:
            msg = f"{self.name} is {size:,} bytes, larger than the {max:,} allowed."
            raise AssertionError(msg)
        return self

    def expect_pages(self, count: int) -> Self:
        """A PDF has exactly ``count`` pages."""
        if self.kind != "pdf":
            msg = f"{self.name} is {_a(self.kind)} file, so it has no pages to count."
            raise AssertionError(msg)
        found = len(self.pages)
        if found != count:
            msg = f"{self.name} has {found} page(s), not {count}."
            raise AssertionError(msg)
        return self

    def expect_text(self, *expected: str | re.Pattern[str], page: int | None = None) -> Self:
        """The file's text contains every one of ``expected``.

        Args:
            expected: Text to find, or regexes to search for. Text matches
                whatever the line breaks and spaces between the words.
            page: Look only on this page of a PDF, counting from 1.
        """
        text = self._page_text(page)
        flat = _normal(text)
        missing = [_shown(e) for e in expected if not _contains(flat, text, e)]
        if missing:
            where = f"page {page} of {self.name}" if page is not None else self.name
            msg = f"{where} doesn't contain {', '.join(missing)}. It reads: {_excerpt(text)}"
            raise AssertionError(msg)
        return self

    def expect_no_text(self, *unwanted: str | re.Pattern[str], page: int | None = None) -> Self:
        """The file's text contains none of ``unwanted``, such as ``"NaN"`` or ``"undefined"``."""
        text = self._page_text(page)
        flat = _normal(text)
        found = [_shown(u) for u in unwanted if _contains(flat, text, u)]
        if found:
            where = f"page {page} of {self.name}" if page is not None else self.name
            msg = f"{where} contains {', '.join(found)}, which it shouldn't."
            raise AssertionError(msg)
        return self

    def expect_files(self, *patterns: str) -> Self:
        """A zip file holds a file matching each glob, like ``"invoices/*.pdf"``."""
        path = self._exists()
        try:
            with zipfile.ZipFile(path) as archive:
                names = [n for n in archive.namelist() if not n.endswith("/")]
        except zipfile.BadZipFile:
            msg = f"{self.name} is {_a(self.kind)} file, not a zip, so it holds no files."
            raise AssertionError(msg) from None
        missing = [p for p in patterns if not any(fnmatch.fnmatchcase(n, p) for n in names)]
        if missing:
            listed = ", ".join(names[:20]) + (" ..." if len(names) > 20 else "")
            msg = f"{self.name} has no file matching {', '.join(missing)}. It holds: {listed}"
            raise AssertionError(msg)
        return self

    def _page_text(self, page: int | None) -> str:
        if page is None:
            return self.text
        pages = self.pages
        if not 1 <= page <= len(pages):
            msg = f"{self.name} has {len(pages)} page(s), so there is no page {page}."
            raise AssertionError(msg)
        return pages[page - 1]


def _contains(flat: str, raw: str, wanted: str | re.Pattern[str]) -> bool:
    if isinstance(wanted, re.Pattern):
        return wanted.search(raw) is not None or wanted.search(flat) is not None
    return _normal(wanted) in flat


def _shown(wanted: str | re.Pattern[str]) -> str:
    return f"/{wanted.pattern}/" if isinstance(wanted, re.Pattern) else repr(wanted)


def _a(kind: str) -> str:
    word = kind.upper() if kind in _UPPER else kind
    article = "an" if kind[:1] in "aeio" or kind in ("html", "xml", "svg", "xlsx") else "a"
    return f"{article} {word}"

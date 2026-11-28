"""Read CSV, TSV, Excel, JSON and JSON Lines into plain Python values.

Tables come back as a :class:`Table`: column names and rows of cells. Cells are
normalised so the same value compares equal whatever file it came from: text
that is a number becomes a number, empty cells become ``None``, and dates
become ISO strings. JSON comes back as it was parsed.
"""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

TABLE_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xlsm"}
JSON_SUFFIXES = {".json", ".jsonl", ".ndjson"}
SUFFIXES = TABLE_SUFFIXES | JSON_SUFFIXES

_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")

Cell = str | float | bool | None


class DataFileError(ValueError):
    """A data file can't be read. The message says which file and how to fix it."""


@dataclass(frozen=True, slots=True)
class Table:
    """Rows with named columns, as read from one sheet or one CSV file.

    Attributes:
        columns: Column names in file order.
        rows: One dict per data row, keyed by column name.
        lines: The row's position in the source (header is row 1), for messages.
    """

    columns: tuple[str, ...]
    rows: tuple[dict[str, Cell], ...]
    lines: tuple[int, ...] = field(default=())

    def line(self, index: int) -> int:
        """The source row number of ``rows[index]``."""
        return self.lines[index] if self.lines else index + 2


def cell(value: Any) -> Cell:
    """Normalise one cell, so ``"1.50"`` from a CSV equals ``1.5`` from Excel."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    if _NUMBER.fullmatch(text):
        number = float(text)
        if math.isfinite(number):
            return number
    return text


def _from_records(records: list[Any], where: str) -> Table:
    if not all(isinstance(r, dict) for r in records):
        msg = f"{where}: to compare it as a table, every item must be an object with named fields."
        raise DataFileError(msg)
    columns: dict[str, None] = {}
    for record in records:
        columns.update(dict.fromkeys(map(str, record)))
    rows = tuple({str(k): cell(v) for k, v in r.items()} for r in records)
    return Table(tuple(columns), rows, tuple(range(1, len(rows) + 1)))


def _header(row: list[Any], path: Path) -> tuple[str, ...]:
    names = [str(c).strip() if c is not None else "" for c in row]
    seen: set[str] = set()
    for number, name in enumerate(names, start=1):
        if not name:
            msg = f"{path}: column {number} has no name. Give every column a header."
            raise DataFileError(msg)
        if name in seen:
            msg = f"{path}: column {name!r} appears twice. Rename one so each column is unique."
            raise DataFileError(msg)
        seen.add(name)
    return tuple(names)


def _rows(raw: list[list[Any]], path: Path) -> Table:
    if not raw:
        return Table((), ())
    columns = _header(raw[0], path)
    rows: list[dict[str, Cell]] = []
    lines: list[int] = []
    for number, values in enumerate(raw[1:], start=2):
        if all(cell(v) is None for v in values):
            continue  # a blank line is not a row
        padded = [*values, *[None] * (len(columns) - len(values))]
        rows.append({name: cell(v) for name, v in zip(columns, padded, strict=False)})
        lines.append(number)
    return Table(columns, tuple(rows), tuple(lines))


def _read_csv(path: Path) -> Table:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".tsv":
        dialect: type[csv.Dialect] | csv.Dialect = csv.excel_tab
    else:
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
    return _rows(list(csv.reader(text.splitlines(), dialect)), path)


def _read_excel(path: Path, sheet: str | None) -> dict[str, Table]:
    try:
        import openpyxl
    except ImportError as exc:
        msg = f"{path}: reading Excel needs the excel extra: pip install 'prodigyqa[excel]'"
        raise DataFileError(msg) from exc
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        names = book.sheetnames
        if sheet is not None and sheet not in names:
            msg = f"{path}: no sheet called {sheet!r}. Sheets: {', '.join(names)}."
            raise DataFileError(msg)
        chosen = [sheet] if sheet is not None else names
        return {
            name: _rows([list(r) for r in book[name].iter_rows(values_only=True)], path)
            for name in chosen
        }
    finally:
        book.close()


def read_json(path: Path) -> Any:
    """Parse a JSON or JSON Lines file."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        if path.suffix.lower() in {".jsonl", ".ndjson"}:
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        return json.loads(text)
    except json.JSONDecodeError as exc:
        msg = f"{path}: not valid JSON: {exc}"
        raise DataFileError(msg) from exc


def read_tables(path: Path, sheet: str | None = None) -> dict[str, Table]:
    """Read a table file as ``{sheet name: table}``. CSV and JSON have one, named ``""``.

    Raises:
        DataFileError: The file is missing, its type is unknown, or it can't be read.
    """
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        return _read_excel(path, sheet)
    if suffix in {".csv", ".tsv"}:
        return {"": _read_csv(path)}
    data = read_json(path)
    if not isinstance(data, list):
        msg = f"{path}: to compare it with a table, the JSON must be a list of objects."
        raise DataFileError(msg)
    return {"": _from_records(data, str(path))}


def as_table(data: Any, where: str) -> Table:
    """A table from in-memory rows: a list of dicts."""
    if not isinstance(data, list):
        msg = f"{where}: to compare it with a table, pass a list of dicts (one per row)."
        raise DataFileError(msg)
    return _from_records(data, where)


def check_path(path: Path) -> Path:
    """Make sure ``path`` is a data file we can read, with a fix when it isn't."""
    if path.suffix.lower() not in SUFFIXES:
        kinds = ", ".join(sorted(SUFFIXES))
        msg = f"{path}: can't compare {path.suffix or 'files without an extension'}. Use {kinds}."
        raise DataFileError(msg)
    if not path.is_file():
        msg = f"{path} doesn't exist."
        raise DataFileError(msg)
    return path

"""Compare two data sets and say exactly where they differ.

``compare`` takes two files (or a file and the rows your code produced) and
returns a :class:`DataDiff`. Tables (CSV, TSV, Excel, or JSON lists of objects
next to one of those) are compared column by column and row by row, matched
by ``key`` when you give one, by position when you don't. Other JSON is
compared as a tree, with a path such as ``$.items[2].price`` for every change.
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prodigyqa.data.load import (
    TABLE_SUFFIXES,
    Cell,
    DataFileError,
    Table,
    as_table,
    cell,
    check_path,
    read_json,
    read_tables,
)
from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

MAX_DIFFERENCES = 100
"""Differences kept in full. The total is always counted."""

Source = str | Path | Any
"""A file path, or data already in memory: a list of dicts, or any JSON value."""

_SHOWN = 60


@dataclass(frozen=True, slots=True)
class Difference:
    """One place where the data differs.

    Attributes:
        where: The row and column (``id=7, price``), or the JSON path (``$.items[2]``).
        message: What differs, with both values.
        kind: ``changed``, ``missing``, ``extra``, ``columns`` or ``duplicate-key``.
    """

    where: str
    message: str
    kind: str = "changed"


@dataclass(slots=True)
class DataDiff:
    """Everything that differs between two data sets.

    Attributes:
        expected: What the expected data was, for messages.
        actual: What the actual data was, for messages.
        differences: The first :data:`MAX_DIFFERENCES` differences.
        total: How many differences there are in all.
        compared: How many rows (tables) or values (JSON) were compared.
    """

    expected: str
    actual: str
    differences: list[Difference] = field(default_factory=list)
    total: int = 0
    compared: int = 0

    @property
    def same(self) -> bool:
        """True when nothing differs."""
        return self.total == 0

    def add(self, where: str, message: str, kind: str = "changed") -> None:
        """Record a difference, keeping the first :data:`MAX_DIFFERENCES` in full."""
        self.total += 1
        if len(self.differences) < MAX_DIFFERENCES:
            self.differences.append(Difference(where, message, kind))

    def report(self, limit: int = 20) -> str:
        """A readable summary: the count, then one line per difference."""
        if self.same:
            return f"{self.actual} matches {self.expected} ({self.compared} compared)."
        lines = [f"{self.actual} differs from {self.expected} in {self.total} place(s):"]
        lines += [f"  {d.where}: {d.message}" for d in self.differences[:limit]]
        if self.total > limit:
            lines.append(f"  ... and {self.total - limit} more")
        return "\n".join(lines)

    def to_check(self, name: str = "data-compare") -> CheckResult:
        """This diff as a check for the report: failed when anything differs."""
        target = f"{self.expected} vs {self.actual}"
        if self.same:
            return CheckResult(
                name,
                Category.FUNCTIONAL,
                Status.PASSED,
                target=target,
                message=f"Same data in both ({self.compared} compared).",
                metrics={"compared": float(self.compared), "differences": 0.0},
            )
        return CheckResult(
            name,
            Category.FUNCTIONAL,
            Status.FAILED,
            target=target,
            message=f"{self.total} difference(s) between {self.expected} and {self.actual}.",
            hint=(
                f"Fix what writes {self.actual}. If the change is intended, "
                f"update {self.expected} to match and commit it."
            ),
            metrics={"compared": float(self.compared), "differences": float(self.total)},
            findings=[
                Finding(d.kind, d.message, Severity.SERIOUS, where=d.where)
                for d in self.differences
            ],
        )


def _show(value: Any) -> str:
    if value is None:
        return "empty"
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    text = value if isinstance(value, str) else repr(value)
    if isinstance(value, str):
        text = repr(text if len(text) <= _SHOWN else text[: _SHOWN - 3] + "...")
    elif len(text) > _SHOWN:
        text = text[: _SHOWN - 3] + "..."
    return text


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _equal(expected: Any, actual: Any, tolerance: float) -> bool:
    a, b = _number(expected), _number(actual)
    if a is not None and b is not None:
        if math.isnan(a) and math.isnan(b):
            return True
        return a == b or abs(a - b) <= tolerance
    return bool(expected == actual) and type(expected) is type(actual)


class _Ignore:
    """Which columns, keys or JSON paths to leave out."""

    def __init__(self, entries: Sequence[str]) -> None:
        self.names = {e for e in entries if not e.startswith("$")}
        self.paths = [_parse_path(e) for e in entries if e.startswith("$")]

    def column(self, name: str) -> bool:
        return name in self.names

    def path(self, path: Sequence[str | int]) -> bool:
        if any(isinstance(p, str) and p in self.names for p in path):
            return True
        for pattern in self.paths:
            if len(path) >= len(pattern) and all(
                want == "*" or want == str(got) for want, got in zip(pattern, path, strict=False)
            ):
                return True
        return False


def _parse_path(text: str) -> list[str]:
    """``$.items[*].price`` -> ``["items", "*", "price"]``."""
    cleaned = text.removeprefix("$").replace("[", ".").replace("]", "")
    return [chunk for chunk in cleaned.split(".") if chunk]


def _render(path: Sequence[str | int]) -> str:
    out = "$"
    for part in path:
        if isinstance(part, int):
            out += f"[{part}]"
        elif part.startswith("["):
            out += part
        else:
            out += f".{part}"
    return out


def _key_of(item: dict[str, Any], key: Sequence[str]) -> tuple[Any, ...] | None:
    if not all(k in item for k in key):
        return None
    return tuple(cell(item[k]) for k in key)


def _label(key: Sequence[str], values: tuple[Any, ...]) -> str:
    return ", ".join(f"{k}={_show(v)}" for k, v in zip(key, values, strict=True))


def _tree(
    diff: DataDiff,
    expected: Any,
    actual: Any,
    path: list[str | int],
    key: Sequence[str],
    ignore: _Ignore,
    tolerance: float,
) -> None:
    if ignore.path(path):
        return
    where = _render(path)
    if isinstance(expected, dict) and isinstance(actual, dict):
        for name, value in expected.items():
            if name not in actual:
                if not ignore.path([*path, name]):
                    diff.add(f"{where}.{name}", f"missing (expected {_show(value)})", "missing")
                continue
            _tree(diff, value, actual[name], [*path, name], key, ignore, tolerance)
        for name in actual.keys() - expected.keys():
            if not ignore.path([*path, name]):
                diff.add(f"{where}.{name}", f"unexpected ({_show(actual[name])})", "extra")
        return
    if isinstance(expected, list) and isinstance(actual, list):
        _list(diff, expected, actual, path, key, ignore, tolerance)
        return
    diff.compared += 1
    if not _equal(expected, actual, tolerance):
        diff.add(where, f"expected {_show(expected)}, got {_show(actual)}")


def _list(
    diff: DataDiff,
    expected: list[Any],
    actual: list[Any],
    path: list[str | int],
    key: Sequence[str],
    ignore: _Ignore,
    tolerance: float,
) -> None:
    where = _render(path)
    keyed_e = [_key_of(i, key) if isinstance(i, dict) else None for i in expected]
    keyed_a = [_key_of(i, key) if isinstance(i, dict) else None for i in actual]
    if key and expected and actual and None not in keyed_e and None not in keyed_a:
        by_key = dict(zip(keyed_a, actual, strict=True))
        for k, item in zip(keyed_e, expected, strict=True):
            assert k is not None  # noqa: S101 - narrowed by the check above
            step = f"[{_label(key, k)}]"
            if k not in by_key:
                diff.add(f"{where}{step}", "missing item", "missing")
            else:
                _tree(diff, item, by_key[k], [*path, step], key, ignore, tolerance)
        for k in set(keyed_a) - set(keyed_e):
            assert k is not None  # noqa: S101 - narrowed by the check above
            diff.add(f"{where}[{_label(key, k)}]", "unexpected item", "extra")
        return
    for index, (e, a) in enumerate(zip(expected, actual, strict=False)):
        _tree(diff, e, a, [*path, index], key, ignore, tolerance)
    for index in range(len(actual), len(expected)):
        diff.add(f"{where}[{index}]", f"missing (expected {_show(expected[index])})", "missing")
    for index in range(len(expected), len(actual)):
        diff.add(f"{where}[{index}]", f"unexpected ({_show(actual[index])})", "extra")


def _row_label(table: Table, index: int, key: Sequence[str], row: dict[str, Cell]) -> str:
    if key:
        return _label(key, tuple(row.get(k) for k in key))
    return f"row {table.line(index)}"


def _index(
    diff: DataDiff, table: Table, key: Sequence[str], prefix: str
) -> dict[tuple[Cell, ...], int]:
    found: dict[tuple[Cell, ...], int] = {}
    for index, row in enumerate(table.rows):
        values = tuple(row.get(k) for k in key)
        if values in found:
            first, here = table.line(found[values]), table.line(index)
            diff.add(
                f"{prefix}{_label(key, values)}",
                f"the key is on rows {first} and {here}; each row needs its own key",
                "duplicate-key",
            )
            continue
        found[values] = index
    return found


def _cells(
    diff: DataDiff,
    columns: Sequence[str],
    expected: dict[str, Cell],
    actual: dict[str, Cell],
    where: str,
    tolerance: float,
) -> None:
    diff.compared += 1
    for column in columns:
        e, a = expected.get(column), actual.get(column)
        if not _equal(e, a, tolerance):
            diff.add(f"{where}, {column}", f"expected {_show(e)}, got {_show(a)}")


def _table(
    diff: DataDiff,
    expected: Table,
    actual: Table,
    sheet: str,
    key: Sequence[str],
    ignore: _Ignore,
    tolerance: float,
) -> None:
    prefix = f"{sheet}!" if sheet else ""
    for name, table in ((diff.expected, expected), (diff.actual, actual)):
        missing = [k for k in key if k not in table.columns]
        if missing and table.rows:
            msg = (
                f"{name}: key column(s) {', '.join(missing)} not found"
                f"{' in sheet ' + repr(sheet) if sheet else ''}. "
                f"Columns: {', '.join(table.columns)}."
            )
            raise DataFileError(msg)
    wanted = [c for c in expected.columns if not ignore.column(c)]
    got = [c for c in actual.columns if not ignore.column(c)]
    for column in wanted:
        if column not in actual.columns:
            diff.add(f"{prefix}columns", f"column {column!r} is missing", "columns")
    for column in got:
        if column not in expected.columns:
            diff.add(f"{prefix}columns", f"unexpected column {column!r}", "columns")
    common = [c for c in wanted if c in actual.columns]

    if key:
        mine = _index(diff, expected, key, prefix)
        theirs = _index(diff, actual, key, prefix)
        for values, index in mine.items():
            row = expected.rows[index]
            where = f"{prefix}{_label(key, values)}"
            if values not in theirs:
                diff.add(where, "row is missing", "missing")
                continue
            _cells(diff, common, row, actual.rows[theirs[values]], where, tolerance)
        for values in theirs.keys() - mine.keys():
            diff.add(f"{prefix}{_label(key, values)}", "unexpected row", "extra")
        return
    for index, (e, a) in enumerate(zip(expected.rows, actual.rows, strict=False)):
        _cells(diff, common, e, a, f"{prefix}row {expected.line(index)}", tolerance)
    for index in range(len(actual.rows), len(expected.rows)):
        diff.add(f"{prefix}row {expected.line(index)}", "row is missing", "missing")
    for index in range(len(expected.rows), len(actual.rows)):
        diff.add(f"{prefix}row {actual.line(index)}", "unexpected row", "extra")


def _as_path(source: Source) -> Source:
    """A path-like object, such as a downloaded :class:`~prodigyqa.files.File`, as a Path."""
    if isinstance(source, os.PathLike) and not isinstance(source, Path):
        return Path(os.fspath(source))
    return source


def _name(source: Source, fallback: str) -> str:
    return str(source) if isinstance(source, str | Path) else fallback


def _is_table_file(source: Source) -> bool:
    return isinstance(source, str | Path) and Path(source).suffix.lower() in TABLE_SUFFIXES


def _tables(source: Source, sheet: str | None, name: str) -> dict[str, Table]:
    if isinstance(source, str | Path):
        return read_tables(check_path(Path(source)), sheet)
    return {"": as_table(source, name)}


def _json(source: Source) -> Any:
    if isinstance(source, str | Path):
        return read_json(check_path(Path(source)))
    return source


def _pairs(
    diff: DataDiff, expected: dict[str, Table], actual: dict[str, Table]
) -> Iterator[tuple[str, Table, Table]]:
    if len(expected) == 1 or len(actual) == 1:
        # A CSV, or one chosen sheet: compare the first table of each side.
        first_e, first_a = next(iter(expected)), next(iter(actual))
        yield (first_e if first_e == first_a else ""), expected[first_e], actual[first_a]
        for extra in list(actual)[1:]:
            diff.add(f"{extra}!", f"unexpected sheet {extra!r}", "extra")
        for missing in list(expected)[1:]:
            diff.add(f"{missing}!", f"sheet {missing!r} is missing", "missing")
        return
    for sheet, table in expected.items():
        if sheet not in actual:
            diff.add(f"{sheet}!", f"sheet {sheet!r} is missing", "missing")
        else:
            yield sheet, table, actual[sheet]
    for sheet in actual.keys() - expected.keys():
        diff.add(f"{sheet}!", f"unexpected sheet {sheet!r}", "extra")


def compare(
    expected: Source,
    actual: Source,
    *,
    key: str | Sequence[str] = (),
    ignore: Sequence[str] = (),
    tolerance: float = 0.0,
    sheet: str | None = None,
) -> DataDiff:
    """Compare two data sets and return every difference.

    Args:
        expected: The approved data: a file path, or rows already in memory.
        actual: The data to check: a file path (or a downloaded ``File``), or rows
            already in memory.
        key: Column(s) that identify a row. Rows are then matched by key, so
            their order doesn't matter. Also matches JSON list items by field.
        ignore: Columns or JSON keys to leave out, like ``"updated_at"``, or
            JSON paths, like ``"$.meta.generated"`` or ``"$.items[*].id"``.
        tolerance: How far apart two numbers may be and still count as equal.
        sheet: The Excel sheet to compare. By default every sheet is compared by name.

    Raises:
        DataFileError: A file is missing or unreadable, or a key column doesn't exist.

    Example:
        .. code-block:: python

            diff = compare("golden/orders.csv", "out/orders.xlsx", key="order_id")
            assert diff.same, diff.report()
    """
    keys = (key,) if isinstance(key, str) else tuple(key)
    expected, actual = _as_path(expected), _as_path(actual)
    diff = DataDiff(_name(expected, "expected data"), _name(actual, "actual data"))
    rules = _Ignore(ignore)
    if _is_table_file(expected) or _is_table_file(actual):
        pairs = _pairs(
            diff,
            _tables(expected, sheet, diff.expected),
            _tables(actual, sheet, diff.actual),
        )
        for name, mine, theirs in pairs:
            _table(diff, mine, theirs, name, keys, rules, tolerance)
        return diff
    _tree(diff, _json(expected), _json(actual), [], keys, rules, tolerance)
    return diff


def assert_same(
    expected: Source,
    actual: Source,
    *,
    key: str | Sequence[str] = (),
    ignore: Sequence[str] = (),
    tolerance: float = 0.0,
    sheet: str | None = None,
) -> None:
    """Fail the test with a readable list of differences unless the data match.

    Takes the same arguments as :func:`compare`.

    Example:
        .. code-block:: python

            from prodigyqa.data import assert_same


            def test_export(tmp_path):
                export_orders(tmp_path / "orders.csv")
                assert_same("tests/golden/orders.csv", tmp_path / "orders.csv", key="id")
    """
    __tracebackhide__ = True
    diff = compare(expected, actual, key=key, ignore=ignore, tolerance=tolerance, sheet=sheet)
    if not diff.same:
        raise AssertionError(diff.report())

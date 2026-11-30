---
title: "Comparing CSV, Excel and JSON data in tests"
description: "Compare CSV, Excel and JSON files in Python tests with assert_same(): every difference by key, row and column, with tolerances and ignored columns."
---

# Comparing data

Reports, exports and API responses go wrong quietly: a column renamed, a
rounding change, a row that disappears. prodigyqa compares the data your code
produced with data you approved, and lists every difference by row and column
(or by JSON path), with both values.

It reads CSV, TSV, Excel (`.xlsx`), JSON and JSON Lines. A table in one format
compares with a table in another: `"2.50"` in a CSV equals `2.5` in Excel.

## In a test

```python
from prodigyqa.data import assert_same


def test_export(tmp_path):
    export_orders(tmp_path / "orders.csv")
    assert_same("tests/golden/orders.csv", tmp_path / "orders.csv", key="order_id")
```

When it fails, pytest shows what differs:

```text
AssertionError: out/orders.csv differs from tests/golden/orders.csv in 3 place(s):
  order_id=1042, total: expected 99.5, got 99.05
  order_id=1043: row is missing
  columns: unexpected column 'discount'
```

Either side can be rows already in memory, so you can check what your code
returns without writing a file: `assert_same("golden/users.json", api.users())`.
Need the differences rather than a failure? `compare()` takes the same
arguments and returns them.

## Options

| Option | What it does |
| --- | --- |
| `key` | Column(s) that identify a row, like `"order_id"` or `["region", "day"]`. Rows are matched by key, so their order doesn't matter, and the report names rows by key. Also matches JSON list items. Without it, rows compare by position. |
| `ignore` | Columns or JSON keys to leave out, like `"updated_at"`. JSON paths work too: `"$.meta"`, `"$.items[*].id"`. |
| `tolerance` | How far apart two numbers may be and still count as equal, like `0.01`. |
| `sheet` | The Excel sheet to compare. By default, workbooks compare sheet by sheet, by name. |

A key that appears on two rows is reported, never silently overwritten.

## In `prodigyqa check`

List the pairs once, and every run compares them, one check per pair:

```toml
[[tool.prodigyqa.data]]
expected = "tests/golden/orders.csv"
actual = "out/orders.csv"
key = "order_id"
ignore = ["exported_at"]
tolerance = 0.01
```

Paths are relative to the config file. With `prodigyqa check --tests`, or
`pytest --qa-nfr`, the comparison runs after the tests, so tests can write the
file it reads. For a quick look without config:

```bash
prodigyqa check --compare tests/golden/orders.csv out/orders.csv
```

| Situation | Status |
| --- | --- |
| The data match | passed |
| Anything differs | failed, one finding per difference (the first 100 are listed, all are counted) |
| The actual file doesn't exist | failed: whatever writes it didn't run |
| The expected file doesn't exist, or a key column is missing | errored, with the fix |

When the change is intended, check the new file, copy it over the expected
one and commit it. The report shows the differing values, so keep secrets
out of golden files.

Excel needs the `excel` extra: `pip install 'prodigyqa[excel]'`. Everything
else is built in.

Why it works this way: [ADR 0016](../adr/0016-data-comparison.md).

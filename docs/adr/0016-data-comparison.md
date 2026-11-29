# 0016. Compare data files with one function and no new dependency

- Status: Accepted
- Date: 2026-11-28

## Context

1.x had `FilesCompare`: a `unittest.TestCase` subclass that loaded files with
pandas, compared workbooks with a hard-coded key column (`"account number"`),
diffed JSON with `jsondiff`, and logged the differences rather than failing.
Teams still need the job it did: checking that an export, a report or an API
response matches data someone approved.

What we weighed (checked 2026-11-28):

- pandas makes loading easy but is a large dependency for comparing a few
  files, and its type inference turns `"007"` into `7` and empty cells into
  `NaN`, which then never equals itself.
- Python's `csv` module, its `Sniffer` (for `;` and tab separated files) and
  `json` are enough to read every format but Excel. `openpyxl`, already the
  `excel` extra for locator files, reads `.xlsx` with `data_only=True` so
  formulas compare by value.
- The useful output is the one a person can act on: the row (by key when there
  is one), the column, and both values.

## Decision

`prodigyqa.data` has two functions: `compare(expected, actual, key=, ignore=,
tolerance=, sheet=)` returns a `DataDiff`, and `assert_same(...)` fails the test
with the differences. Either side is a file or data in memory.

- Tables are compared when either side is CSV, TSV or Excel; a JSON list of
  objects then counts as a table. Cells are normalised the same way for every
  format: text that is a number becomes a number, empty becomes `None`, dates
  become ISO strings. So the same data compares equal across formats.
- With a `key`, rows are matched by key and named by it; a duplicate key is a
  difference. Without one, rows compare by position. Missing and extra
  columns are reported once each.
- Other JSON is compared as a tree, with a `$.path` for every difference.
  `key` also matches list items, and `ignore` takes names or paths with `*`.
- Numbers compare with an absolute `tolerance`. `1` and `1.0` are equal;
  `1` and `"1"` and `true` are not.
- `[[tool.prodigyqa.data]]` lists pairs for `prodigyqa check` and
  `--qa-nfr`, one `data-compare` check each, run after the tests.
  `prodigyqa check --compare EXPECTED ACTUAL` does one pair with no config.
- No new dependency. Excel needs the existing `excel` extra.

## Consequences

- One import and one line per comparison, and the failure says where.
- We don't infer types beyond numbers, so `"2026-01-01"` and a date cell
  compare as the same text, but `"1,000"` stays text.
- Only the first 100 differences are listed; all are counted.
- The report shows differing values. Golden files with personal data put that
  data in the report too, which the guide says.

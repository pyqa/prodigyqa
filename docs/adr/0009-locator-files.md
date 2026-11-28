# 0009. Named locators in files, with ambiguity as an error

- Status: Accepted
- Date: 2026-11-28

## Context

Issue 25 asked for an object repository in JSON, YAML and Excel, and for a
fix to duplicates: when one entry has a locator strategy and a value and
another has only the value, which one is right? In 1.x the strategy was found
by substring (`"NAME" in "CLASS_NAME"`), so `By.CLASS_NAME` silently became
`By.NAME`, and JSON and YAML parsers keep the last of two duplicate keys
without a word. Both make a test find the wrong element with no error.

## Decision

- Locator files map names to locators. Nested tables become dotted names
  (`[login] email = ...` is `login.email`), used as `ui["login.email"]`.
- Formats: TOML and JSON with the standard library; YAML with the `yaml` extra
  (PyYAML); CSV with the standard library and Excel `.xlsx` with the `excel`
  extra (openpyxl), both with the columns `name, by, value, accessible_name,
  exact`. Spreadsheets suit teams who keep locators with manual testers.
- An entry is either a 2.0 strategy (`role` and `name`, `label`,
  `placeholder`, `text`, `test_id`, `css`, `xpath`) or the classic
  `by` and `value` pair, where `by` is a 2.0 strategy or a Selenium name
  (`ID`, `By.CLASS_NAME`, ...), matched exactly.
- Ambiguity fails at load, before any test runs, with the file and the fix:
  a name defined twice (in one file, or across files: no silent override),
  an entry that mixes two strategies, or `value` and `locatorvalue` that
  disagree. Our JSON and YAML loaders reject duplicate keys; TOML already does.
- `value` without `by` means `by = "ID"`, as in 1.x, so `{value = "email"}`
  and `{by = "ID", value = "email"}` are the same element. Different names
  that find the same element load, and the run prints one line naming them.
- Files are listed in `locators` in `[tool.prodigyqa]`, relative to that
  config file, and loaded once per session.

## Consequences

- A renamed button is one edit in one file, and a typo in a name gets
  "Did you mean 'login.email'?".
- No precedence rules to learn: if two definitions could disagree, prodigyqa
  stops and asks you to keep one.

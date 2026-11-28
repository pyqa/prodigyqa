# 0006. Be a pytest plugin, not a second test runner

- Status: Accepted
- Date: 2026-11-28

## Context

1.x made users inherit from `BrowserActions(unittest.TestCase)`. The browser
started in `__init__` and closed in `__del__`, so every collected test opened
a browser, nothing closed on failure, and tests couldn't run in parallel.
pytest (9.2.0 on 2026-10-27) is the standard Python runner. Its plugin system
(`pytest11` entry points, hooks, fixtures, `pytester`) is how the ecosystem
extends it, and pytest-xdist ships `user_properties` from workers to the
controller.

## Decision

- prodigyqa is a pytest plugin registered through the `pytest11` entry point.
  It is active as soon as it is installed, prints one summary line, and writes
  nothing to disk until asked (`--qa-report=DIR` or `qa_report` in config).
- Each test's setup, call and teardown reports fold into one functional
  `CheckResult`: a failure in the call is `failed`, a failure in setup or
  teardown is `errored`, skips and expected failures are `skipped` with their
  reason. Tracebacks are kept as evidence.
- Session state lives in a recorder object registered per session, not in
  module globals, so nested runs (such as `pytester`) stay isolated.
- The `qa` fixture lets a test attach evidence or record extra checks. Both
  travel through `user_properties` as plain JSON, so `-n auto` produces one
  report with no extra setup.
- The session exit code follows the one verdict: a run where every test passes
  still fails if a recorded gate (for example accessibility) failed.
- Resources such as the browser come from fixtures, so they close even when a
  test fails.

## Consequences

- Existing pytest suites gain the report and NFR checks without being
  rewritten.
- We inherit pytest's options, markers, selection and parallelism for free.
- We depend on pytest's hook API; CI tests against the locked pytest and the
  plugin declares `pytest>=8.4`.

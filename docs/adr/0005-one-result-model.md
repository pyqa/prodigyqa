# 0005. One result model for tests, NFR checks and evals

- Status: Accepted
- Date: 2026-11-28

## Context

A release gate today reads many reports: pytest's terminal output, an
accessibility scanner, a Lighthouse run, a security header scan and, more and
more, LLM eval dashboards. Each has its own format, so nobody gets one
verdict. Agentic, data-quality and telemetry evals all have the same shape as
a test: run something, capture evidence, score it against a threshold, gate on
it. Allure, the Playwright HTML report and k6 thresholds each solved part of
this; none unifies it.

## Decision

prodigyqa has one model in `prodigyqa/results.py`:

- `Run` holds every `CheckResult` from one invocation, plus the profile and
  environment.
- `CheckResult` has a `category` (functional, performance, accessibility,
  security, reliability, observability, visual, ai-cost), a `status`
  (errored, failed, warned, passed, skipped), a one-line `message`, a `hint`,
  `metrics` with units in the key, `findings` and `evidence`, and an optional
  `score` between 0 and 1.
- `gate` borrows k6's idea of thresholds: a problem in a gating check fails the
  run, while a non-gating problem warns. The `release` profile turns warnings
  into failures, so teams can tighten when they are ready.
- The verdict is derived from the checks, never stored separately, and an
  error always counts as a failure.
- The model serialises to `results.json` with a `schema_version`. Readers
  refuse newer schemas with a clear message instead of guessing.
- Evidence never holds secrets. Checks record cookie names and flags, never
  values.

It is plain standard-library dataclasses, so the core install needs no
validation library.

## Consequences

- The HTML report, JUnit XML, the terminal summary and the future MCP server
  all render the same object.
- New tracks (API, MCP, evals) add checks and categories, not new formats.
- Changing a field is a schema change and needs a version bump and a reader
  for the old version.

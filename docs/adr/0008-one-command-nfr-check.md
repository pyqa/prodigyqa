# 0008. Check every NFR from one page load, in one command

- Status: Accepted
- Date: 2026-11-28

## Context

The project's first principle is that the engineer should not have to manage
many tools: "all NFRs should be able to be checked in one go". Today a team
wires Lighthouse for performance, axe for accessibility, a header scanner for
security and log scraping for reliability, each with its own config, report and
exit code.

What a single browser page load can tell us, per current public guidance
(checked 2026-11-28):

- Performance: the "good" Core Web Vitals thresholds are LCP at or under
  2.5 s, INP at or under 200 ms and CLS at or under 0.1 (web.dev). LCP and CLS
  are readable from buffered `PerformanceObserver` entries after load in
  Chromium. INP needs real interactions, so a passive load can't measure it.
- Accessibility: axe-core 4.14 (bundled by axe-playwright-python 0.1.9) runs
  the WCAG 2.2 A and AA rule tags. Automated rules catch only part of WCAG, so
  passing is necessary, not sufficient.
- Security: the OWASP Secure Headers Project lists CSP, HSTS,
  X-Content-Type-Options, frame protection and Referrer-Policy. HTTPS, mixed
  content and cookie flags are visible from the browser.
- Reliability: uncaught page errors, console errors, failed requests and 4xx
  and 5xx responses are all observable events.

## Decision

- One `PageVisit` holds the evidence from one load. Checks are pure functions
  `(PageVisit, Thresholds) -> CheckResult`, so they are fast to unit-test and
  a crashing check is reported as errored without hiding the others.
- Gates fail, everything else warns: LCP and CLS over budget; serious or
  critical axe violations; plain HTTP off localhost, mixed content and
  non-Secure cookies on HTTPS; page errors, a failing document and 5xx
  responses. Missing headers, slow TTFB, console errors and 4xx warn.
- What we can't measure is skipped with the reason, never passed. INP is
  noted on every performance check. Observability, visual and AI-cost checks
  are listed as "planned for 2.0 beta", so the report never implies coverage
  it doesn't have.
- Evidence is recorded without secrets: query strings dropped, only security
  headers kept, cookie names and flags but never values, axe node HTML dropped.
- `prodigyqa check URL...` loads each URL in a fresh browser context.
  `prodigyqa check --tests PATH` runs the tests with `--qa-nfr`, which checks
  every page the `ui` fixture opens, and keeps the worst result per check and
  page. Both write one report and use one exit code: 0 pass, 1 fail, 2 usage,
  3 internal. `--json` prints the results for scripts and coding agents.
- Thresholds have defaults and are overridden in `[tool.prodigyqa.thresholds]`
  or `prodigyqa.toml`. Unknown keys are errors that list the valid ones.
- Third-party checks plug in through the `prodigyqa.checks` entry point group.

## Consequences

- One command, one config table, one report, one exit code for four NFRs.
- Lab numbers from one load are noisy; they catch regressions, not field
  performance. Real-user monitoring stays out of scope.
- Header and cookie checks are a baseline, not a security test; the report
  says to run a DAST scan before release.
- `--qa-nfr` adds an axe run to every `ui.open()`, so it is off by default in
  plain pytest runs and on in `prodigyqa check`.

# 0007. Drive browsers with Playwright through pytest-playwright

- Status: Accepted. Its deferral of Selenium is superseded by [0019](0019-selenium-backend.md).
- Date: 2026-11-28

## Context

1.x wrapped Selenium with dict locators (`{"locatorvalue": ..., "by": "By.ID"}`),
explicit waits and JavaScript fallbacks. On 2026-11-28, `playwright` 1.65.2
(14 Nov 2026) and `pytest-playwright` 0.10.0 (8 Oct 2026) are current on PyPI.
Playwright auto-waits on every action and assertion, ships role, label and text
locators that match how users and screen readers find things, and records
traces that open offline. pytest-playwright already provides browser fixtures
and the `--browser`, `--headed`, `--tracing` and `--screenshot` options.
Selenium 4 has moved to WebDriver BiDi and remains common on device grids.

## Decision

- The `ui` fixture wraps pytest-playwright's `page`, so every pytest-playwright
  option keeps working and we do not maintain a browser launcher.
- `ui.find()` takes exactly one way to find an element, in Playwright's
  recommended order: role and name, label, placeholder, text, test id, then CSS
  or XPath as a last resort. Giving none, or two, is an error with an example.
- 1.x dict locators are still accepted and converted to safe attribute
  selectors (`[id="..."]`), so old page objects keep working while teams move
  to role locators.
- `ui.page` is the plain Playwright `Page`; nothing is hidden.
- `ui.open()` is the single hook where page-level NFR checks run (ADR 0008).
- Playwright and friends are in the `ui` extra. Without it, the `ui` fixture
  fails with the exact install commands.
- Selenium (BiDi) as a second backend is deferred to 2.0 beta. The seam is
  `LocatorSpec`, which is backend-neutral, so a Selenium resolver can be added
  without changing tests.
- Real-browser tests run in a dedicated CI job that installs Chromium and
  fails, rather than skips, when the browser is missing.

## Consequences

- Tests read like the page: `ui.find(role="button", name="Sign in")`.
- Locators that only work through CSS hint at missing labels or roles, which
  is an accessibility smell the a11y check will also report.
- We follow Playwright's release cadence; Dependabot proposes updates weekly.

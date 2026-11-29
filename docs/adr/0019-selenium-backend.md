# 0019. Add Selenium as a second browser backend, behind the same `ui`

- Status: Accepted
- Date: 2026-11-29

## Context

ADR 0007 chose Playwright and deferred Selenium (WebDriver BiDi) to a later
release, with `LocatorSpec` as the seam. Many teams still run on Selenium:
their browsers sit on a Selenium Grid or a device cloud, their security team
has approved Selenium and not Playwright, or they are moving from 1.x one
suite at a time.

What we weighed (checked 2026-11-29):

- `selenium` 4.54.0 is current on PyPI. It supports WebDriver BiDi on Chrome,
  Edge and Firefox, through `driver.network` (request, response and fetch-error
  events) and `driver.script` (console messages and JavaScript errors).
  Selenium Manager finds or downloads the matching driver.
- Plain Selenium leaves waiting to the test: `WebDriverWait` and expected
  conditions, written out each time. Most Selenium helper frameworks exist to
  hide that, and grow large doing it.
- Playwright's locators by role, label, placeholder, text and test id have no
  Selenium equivalent. WebDriver can compute an element's role and accessible
  name, but one element per round trip, which is too slow for finding.
- The NFR checks need what the page did while it loaded. On Playwright the
  probe listens to page events; BiDi gives the same events.

## Decision

- `backend = "selenium"` in `[tool.prodigyqa]`, `--qa-backend selenium` or
  `qa_backend` in the ini file makes the `ui` fixture a `SeleniumUI`. Tests
  don't change: `open`, `find`, `ui["name"]`, `expect` and the locator
  arguments are the same, and so are the element methods tests use most
  (`click`, `fill`, `press`, `check`, `select_option`, `hover`, `text_content`,
  `input_value`, `count`, `first`, `last`, `nth`).
- Elements wait until exactly one element matches and it is visible and
  enabled, for up to `timeout_s`. More than one match is an error that names
  `.first`, `.last` and `.nth()`, as Playwright's strict locators do. The
  waits live in prodigyqa, so tests have no `WebDriverWait`.
- Role, label, placeholder, text and test-id locators run as one script in the
  page, with the common implicit roles and an accessible name computed the way
  browsers do for the usual cases (`aria-labelledby`, `aria-label`, `<label>`,
  `alt`, then the text). CSS and XPath use `find_elements`.
- `[tool.prodigyqa.selenium]` sets the browser, headless mode, a Grid URL and
  the timeout. A Grid URL's secrets come from the environment as `${NAME}`.
  Each test gets its own browser, so state never leaks between tests.
- WebDriver BiDi is turned on. `SeleniumProbe` feeds its events to the same
  `EventLog` the Playwright probe uses, so both produce one `PageVisit` and the
  NFR checks don't know which backend loaded the page. Without BiDi, the NFR
  checks fail with what to upgrade, rather than pass with nothing seen.
- `prodigyqa check URL --backend selenium` loads URLs the same way, in one
  browser whose cookies are cleared between pages.
- The `selenium` extra installs Selenium, and `axe-playwright-python` for the
  axe-core script the accessibility check runs. That package depends on the
  `playwright` Python package, but no Playwright browser is downloaded.
- This supersedes only the deferral in ADR 0007. Playwright stays the default.

## Consequences

- A suite can move between backends with one setting, so teams can try
  Selenium on their Grid, or move off it, without rewriting tests.
- The in-page role and name rules are an approximation of the accessibility
  tree. A page with unusual ARIA can match differently on the two backends;
  test ids and labels match the same everywhere.
- Selenium starts a browser per test, which is slower than Playwright's
  per-test context. Teams that need speed on Selenium can run tests in
  parallel with pytest-xdist.
- Playwright-only features (traces, `--headed`, `--browser`) stay on
  Playwright. `ui.page` is the `WebDriver` on Selenium, for anything else.

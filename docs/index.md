---
title: "Python test framework for UI, API and NFR checks"
description: "A Python test framework and pytest plugin: browser tests on Playwright or Selenium, plus accessibility, performance, security, API and visual checks in one report."
---

# prodigyqa

**Check every non-functional requirement in one go.**

prodigyqa is a Python test framework and pytest plugin. Write browser tests on
Playwright or Selenium, test APIs against their OpenAPI spec, compare
screenshots with approved baselines, and check every page for accessibility
(WCAG 2.2 AA with axe-core), Core Web Vitals and security headers, all in one
report.

```bash
pip install 'prodigyqa[ui]' && playwright install chromium
prodigyqa check https://your-site.example
```

One page load gives you performance, accessibility, security and reliability
checks, one report that opens on what needs your attention, and one exit code
for CI. Add `--tests tests/` and every page your tests open is checked too.

- New here? Start with the [quickstart](quickstart.md).
- Want the details? Read [the NFR check](guide/nfr-check.md).
- Writing browser tests? See [browser tests](guide/browser.md),
  [Selenium and Grids](guide/selenium.md) and [locator files](guide/locators.md).
- Checking how pages look? See [visual checks](guide/visual.md) and
  [crawling a site](guide/crawl.md).
- Comparing data files or checking downloads? See [data](guide/data.md) and
  [downloads and files](guide/files.md).
- Tests that need an account? See [signing in](guide/sign-in.md).
- Testing how a page copes with a slow or failing API? See
  [network calls](guide/network.md).
- Want every run in the same container? See [where checks run](guide/executors.md).
- Coming from 1.x? Read the [migration guide](migration.md).
- Using a coding agent? Point it at [llms.txt](llms.txt) and the repository's
  `AGENTS.md`.


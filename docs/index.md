# prodigyqa

**Check every non-functional requirement in one go.**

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
- Comparing data files? See [data](guide/data.md).
- Want every run in the same container? See [where checks run](guide/executors.md).
- Coming from 1.x? Read the [migration guide](migration.md).
- Using a coding agent? Point it at [llms.txt](llms.txt) and the repository's
  `AGENTS.md`.


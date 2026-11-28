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
- Writing browser tests? See [browser tests](guide/browser.md) and
  [locator files](guide/locators.md).
- Coming from 1.x? Read the [migration guide](migration.md).
- Using a coding agent? Point it at [llms.txt](llms.txt) and the repository's
  `AGENTS.md`.

prodigyqa 2.0 is in alpha.

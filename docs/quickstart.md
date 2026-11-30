---
title: "Quickstart: test a website with Python in 5 minutes"
description: "Install prodigyqa, check a page for accessibility, Core Web Vitals and security headers, write a pytest browser test and run it in CI, in five minutes."
---

# Quickstart: five minutes

## 1. Install (1 minute)

```bash
pip install 'prodigyqa[ui]'
playwright install chromium
```

Python 3.11 or newer. With uv: `uv add --dev 'prodigyqa[ui]'`.

## 2. Check a page (1 minute)

```bash
prodigyqa check https://your-site.example
```

You get one line per problem and `prodigyqa-report/report.html`. Open it: it
starts with what needs your attention, and every problem has a fix next to it.
Exit code 0 means passed (warnings allowed), 1 means a gate failed.

No site to point at yet? Run plain `prodigyqa check` in your project folder:
it checks the project's own files (config, deploy files, migrations, secrets
and dependencies) with no app running. See
[Checking the project's files](guide/code.md).

## 3. Write a browser test (2 minutes)

```python
# tests/test_sign_in.py
def test_sign_in(ui):
    ui.open("https://your-site.example/login")
    ui.find(label="Email").fill("me@example.com")
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Welcome")).to_be_visible()
```

```bash
pytest --qa-report=prodigyqa-report
```

There's no base class to inherit and no driver to manage. `ui` waits for
elements on its own.

## 4. Check every page your tests open (1 minute)

```bash
prodigyqa check --tests tests/
```

Your tests run, and each page they open is checked for performance,
accessibility, security and reliability. One report, one exit code.

## In CI

```yaml
- run: pip install 'prodigyqa[ui]' && playwright install --with-deps chromium
- run: prodigyqa check --tests tests/ --profile release
```

`--profile release` fails on warnings too. Upload `prodigyqa-report/` as an
artifact, and feed `junit.xml` to your CI's test view.

## Next

- [The NFR check](guide/nfr-check.md): what is checked and how to change budgets
- [Browser tests](guide/browser.md) and [locator files](guide/locators.md)
- [Visual checks](guide/visual.md): approve how a page looks, then catch changes
- [Configuration](guide/config.md)

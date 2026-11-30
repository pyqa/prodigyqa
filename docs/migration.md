---
title: "Migrating from prodigyqa 1.x to 2.0"
description: "What replaced what in prodigyqa 2.0: the 1.x Selenium BrowserActions, ApiTester, image and file compare, Spider and SpellChecker, and the same test before and after."
---

# Migrating from prodigyqa 1.x

prodigyqa 2.0 is a rewrite (see [ADR 0002](adr/0002-rewrite-as-2-0.md)). It keeps
the idea of one install for UI, API and release checks, but it is built as a
pytest plugin on current libraries. If you need 1.x, pin it:

```bash
pip install "prodigyqa<2"
```

## What replaced what

| 1.x | 2.0 | Status |
|-----|-----|--------|
| `BrowserActions(unittest.TestCase)` on Selenium | the `ui` pytest fixture on Playwright, or on Selenium with `backend = "selenium"` ([Selenium guide](guide/selenium.md)) | done |
| Dict locators `{"locatorvalue": ..., "by": "By.ID"}` | role, label and text locators; old dicts still work through `ui.find(legacy_dict)` | done |
| Browser opened in `__init__`, closed in `__del__` | fixtures open and close the browser, even when a test fails | done |
| Errors caught with `except BaseException` | failures always surface with a clear message | done |
| `pytest-html` report | `report.html`, `results.json` and JUnit XML from one result model | done |
| Accessibility check (work in progress) | axe-core on every page in `prodigyqa check` | done |
| `ApiTester` on `requests` | The `api` fixture on httpx, checked against your spec, and API fuzzing with `prodigyqa check --api` ([API guide](guide/api.md)) | done |
| `ImageCompare` (SSIM) | `visual.check()` and baselines, or `compare_images()` ([visual guide](guide/visual.md)) | done |
| `FilesCompare` (CSV, Excel, JSON) | `assert_same()` and `[[tool.prodigyqa.data]]` ([data guide](guide/data.md)) | done |
| `SpellChecker`, `Spider` | `prodigyqa check URL --crawl`: `broken-links` and `spelling` ([crawl guide](guide/crawl.md)) | done |
| `Utilities.captcha_to_text` | dropped; tests should not solve CAPTCHAs | removed |

## The same test, before and after

1.x:

```python
from prodigyqa import BrowserActions


class TestLogin(BrowserActions):
    def test_login(self):
        self.open("https://example.com/login")
        self.send_keys({"locatorvalue": "email", "by": "By.ID"}, "me@example.com")
        self.click({"locatorvalue": "submit", "by": "By.ID"})
```

2.0:

```python
def test_login(ui):
    ui.open("https://example.com/login")
    ui.find(label="Email").fill("me@example.com")
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Welcome")).to_be_visible()
```

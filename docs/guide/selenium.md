---
title: "Selenium tests in Python, locally or on a Grid"
description: "Run the same pytest browser tests on Selenium WebDriver, locally or on a Selenium Grid or device cloud, with automatic waits and WebDriver BiDi."
---

# Selenium and Grids

The `ui` fixture can drive the browser with Selenium instead of Playwright:
on this machine, or on a Selenium Grid or device cloud. Your tests don't
change.

```bash
pip install 'prodigyqa[selenium]'
```

```toml
[tool.prodigyqa]
backend = "selenium"
```

Or try it for one run with `pytest --qa-backend selenium`. Chrome, Edge or
Firefox must be installed; Selenium finds or downloads the matching driver.

## The same tests

Everything in [Browser tests](browser.md) works the same:

```python
def test_sign_in(ui):
    ui.open("https://shop.example/login")
    ui.find(label="Email").fill("me@example.com")
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Welcome back")).to_be_visible()
```

There is no `WebDriverWait` to write. Every action waits, for up to
`timeout_s`, until exactly one element matches and it is visible and enabled.
Every `expect` waits too. If more than one element matches, the test fails and
tells you to use `.first`, `.last` or `.nth(i)`, so it never clicks the wrong
one.

| On an element | Does |
| --- | --- |
| `click()`, `dblclick()`, `hover()` | clicks or points, once nothing covers it |
| `fill("text")`, `clear()`, `press("Enter")` | types into a field; keys as Playwright names them, like `"Control+A"` |
| `check()`, `uncheck()`, `select_option("NL")` | ticks a box; picks an option by value or text |
| `text_content()`, `inner_text()`, `input_value()`, `get_attribute("href")` | reads it |
| `count()`, `first`, `last`, `nth(i)`, `all()`, `find(...)` | picks among matches, or looks inside |
| `element` | the Selenium `WebElement`, for anything else |

`ui.expect(element)` has `to_be_visible`, `to_be_hidden`, `to_be_enabled`,
`to_be_disabled`, `to_be_checked`, `to_have_text`, `to_contain_text`,
`to_have_value`, `to_have_attribute` and `to_have_count`, each with a `not_`
form. `ui.expect(ui.page)` has `to_have_title` and `to_have_url`. Text can be a
string or a compiled regular expression.

`ui.page` and `ui.driver` are the plain Selenium `WebDriver`.

## Browser, headless and Grid

```toml
[tool.prodigyqa.selenium]
browser = "firefox"        # chrome (default), firefox or edge
headless = true            # the default
remote_url = "https://${GRID_USER}:${GRID_KEY}@grid.example/wd/hub"
timeout_s = 10             # how long actions and expect wait
```

Write a Grid's secrets as `${NAME}`: the value comes from your environment,
never from the config. Each test gets its own browser, so nothing carries
over between tests. Run tests in parallel with `pytest -n auto` when that is
too slow.

## NFR checks on Selenium

`--qa-nfr` and `prodigyqa check` check every page the `ui` fixture opens, the
same as on Playwright. prodigyqa turns on WebDriver BiDi to see the page's
requests and console, so you need Selenium 4.54 or later, and on a Grid, a
recent Grid 4 release, which passes BiDi through. Without BiDi, the checks
fail and say what to upgrade.

To check URLs with no test, on Selenium:

```bash
prodigyqa check https://shop.example --backend selenium
```

## What stays on Playwright

Traces, `--headed` and `--browser` are pytest-playwright options, so they
only apply on Playwright. Role and name locators on Selenium follow the usual
accessibility rules for roles and names, computed in the page; a page with
unusual ARIA can match differently on the two backends, while labels and
test ids match the same everywhere. See
[ADR 0019](../adr/0019-selenium-backend.md) for why.

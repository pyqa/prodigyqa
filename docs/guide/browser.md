---
title: "Browser tests with pytest and Playwright"
description: "Write readable browser tests in Python with the prodigyqa ui fixture: find elements by role, label or test id, with automatic waits on Playwright."
---

# Browser tests

The `ui` fixture is a Playwright page with friendlier locators. It needs
`pip install 'prodigyqa[ui]'` and `playwright install chromium`.

```python
def test_checkout(ui):
    ui.open("https://shop.example/")
    ui.find(role="link", name="Cart").click()
    ui.expect(ui.find(test_id="cart-total")).to_have_text("$0.00")
```

## Finding elements

Give `ui.find()` exactly one way to find the element, best first:

| Argument | Finds | Example |
| --- | --- | --- |
| `role` and `name` | what users and screen readers see | `ui.find(role="button", name="Save")` |
| `label` | a form field by its label | `ui.find(label="Email")` |
| `placeholder` | a field by its placeholder | `ui.find(placeholder="Search")` |
| `text` | visible text | `ui.find(text="Welcome back")` |
| `test_id` | `data-testid` | `ui.find(test_id="cart")` |
| `css`, `xpath` | a last resort | `ui.find(css="main > h1")` |

Add `exact=True` to match text exactly. If you need a selector, the page is
often missing a label or role, which the accessibility check reports too.

1.x dict locators still work: `ui.find({"locatorvalue": "email", "by": "By.ID"})`.
To name elements once and reuse them, use [locator files](locators.md).

## Waiting and asserting

Playwright waits for elements to be ready before acting, so there are no
sleeps. Assert with `ui.expect(locator)`, which waits too:
`ui.expect(ui.find(text="Saved")).to_be_visible()`.

## Browsers, headed runs and traces

`ui` is built on pytest-playwright's `page`, so its options work:

```bash
pytest --browser firefox --headed
pytest --tracing retain-on-failure   # open the trace with: playwright show-trace
```

`ui.page` is the plain Playwright `Page` whenever you need more.

## On Selenium

Set `backend = "selenium"` to run the same tests through Selenium, on this
machine or on a Selenium Grid. See [Selenium and Grids](selenium.md).

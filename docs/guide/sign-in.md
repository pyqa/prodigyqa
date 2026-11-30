---
title: "Sign in once per test run in pytest, with two-step codes"
description: "Sign in once per pytest run on Playwright or Selenium, share the saved session across xdist workers, and type TOTP two-step codes for test accounts from a secret in the environment."
---

# Signing in

Most page tests start behind a sign-in. Signing in through the form in every
test is slow and is the first thing to break. prodigyqa signs in once per run
for each test account, saves the session, and starts every test that needs it
already signed in, on Playwright and on Selenium.

## Sign in once

Write how to sign in once, in `conftest.py`, and mark the tests that need it:

```python
# conftest.py
import os

from prodigyqa.auth import sign_in


@sign_in("admin")
def admin(ui):
    ui.open("https://app.example/login")
    ui.find(label="Email").fill(os.environ["ADMIN_EMAIL"])
    ui.find(label="Password").fill(os.environ["ADMIN_PASSWORD"])
    ui.find(role="button", name="Sign in").click()
    ui.expect(ui.find(text="Dashboard")).to_be_visible()
```

```python
# test_reports.py
import pytest


@pytest.mark.signed_in("admin")
def test_reports(ui):
    ui.open("https://app.example/reports")  # already signed in
```

The first test marked `signed_in("admin")` runs your sign-in in a browser of
its own and saves the session: its cookies, local storage and, on Playwright,
IndexedDB. Every later test starts from that copy, in a fresh browser. End
your sign-in on something only a signed-in page shows, like the dashboard
above, so a sign-in that didn't work fails right there.

Use plain `@sign_in` to name the account after the function, and register as
many accounts as your tests need:

```python
@sign_in
def shopper(ui): ...
```

A test marked with an account that has no sign-in fails with the accounts
that do, and the code to add the missing one.

## Parallel runs

With pytest-xdist (`-n auto`), the workers share one sign-in per account: the
first worker to need it signs in while the others wait, then all of them read
the same saved session. If the sign-in fails, the test that ran it shows the
real error, and every other test for that account fails at once with the same
reason rather than trying again.

The saved sessions live in pytest's temporary folder, readable only by you,
and are deleted when the run ends. They never go in the report.

## Two-step codes

Test accounts with two-step sign-in (TOTP, the six-digit codes from an
authenticator app) work too. Keep the account's secret in an environment
variable, or your CI's secrets, and let `totp()` type the current code:

```python
from prodigyqa.auth import sign_in, totp


@sign_in("admin")
def admin(ui):
    ...
    ui.find(label="Code").fill(totp("ADMIN_TOTP_SECRET"))
```

`totp()` takes the name of the variable, never the secret itself, so the
secret stays out of your code and your repository. Set it to the text the
site shows under "can't scan the code", or to the `otpauth://` link inside
the QR code, which also carries the code's length, period and algorithm.

It waits for the next code when the current one has less than three seconds
left, so a code never runs out between typing and submitting, and it never
hands out the same code twice, since sites refuse a code that was just used.
`totp_code(secret, at=...)` is the plain RFC 6238 calculation, for anything
else.

## On Selenium

On Selenium the session is saved and restored through WebDriver BiDi, which
the `ui` fixture turns on for Chrome, Edge and Firefox. Cookies for every
site are restored, and local storage for the page the sign-in ended on.
Sites that keep their session only in IndexedDB need Playwright.

## Without the `ui` fixture

On Playwright, the session is Playwright's own storage state, so you can use
it with `browser.new_context(storage_state=...)` anywhere. For a session
saved outside the `ui` fixture, call `prodigyqa.auth.playwright_state()` or
`selenium_state()` and `restore_selenium_state()` yourself.

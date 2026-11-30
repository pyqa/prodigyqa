# 0024. Sign in once per run, shared by every worker, with TOTP in the standard library

- Status: Accepted
- Date: 2026-11-30

## Context

Page tests usually start behind a sign-in. Signing in through the form in
every test is slow, puts load on the auth service, and trips rate limits and
lockouts. Playwright saves a context's storage state (cookies, local storage
and, from 1.51, IndexedDB) and starts a context from it. Selenium has no such
call, but WebDriver BiDi (`storage.getCookies` and `storage.setCookie`) reads
and writes every cookie, HttpOnly ones included, which classic WebDriver can
only do for the current site.

pytest-xdist workers are separate processes, so a session-scoped fixture runs
once per worker, not once per run. Each worker's temporary folder sits inside
the controller's, which every worker can reach.

Test accounts increasingly need a two-step code. TOTP (RFC 6238) is a few
lines of HMAC; pyotp would add a dependency for that.

## Decision

`@sign_in("account")` registers a function that signs in on the `ui` it is
given. `@pytest.mark.signed_in("account")` makes the `ui` fixture start
signed in. The first process to need an account takes a lock file
(`O_CREAT | O_EXCL`) in the controller's temporary folder, signs in and
writes the session there; the others wait for the file. A failure is written
too, so every other test for that account fails fast with the same reason.
The folder is readable only by the user and is deleted when the run ends.

On Playwright the sign-in runs in its own context, through pytest-playwright's
`new_context` fixture, and each test gets a new context from the saved state.
On Selenium the first test signs in on its own browser and the state is read
through BiDi into Playwright's storage-state format; later tests restore its
cookies and local storage before they start.

`totp("ENV_NAME")` reads the secret from the environment, never from code or
config, and accepts base32 text or an `otpauth://` link. It is written on the
standard library (`hmac`, `hashlib`, `base64`), checked against the RFC 6238
test vectors. It waits out a code with less than three seconds left and never
gives the same code twice in a process.

## Consequences

- A suite of hundreds of page tests signs in once per account per run, also
  under `-n auto`.
- A session that expires during a long run is not refreshed; the tests after
  that point fail at their first page. Runs long enough to hit that can sign
  in in a fixture of their own.
- On Selenium, local storage is restored only for the page the sign-in ended
  on, and IndexedDB not at all. Playwright restores both.
- No new dependency.

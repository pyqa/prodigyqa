# 0025. Fake and watch network calls with each backend's own interception

- Status: Accepted
- Date: 2026-11-30

## Context

Page tests need to show how a page copes with a slow, failing or odd API,
and to check which calls it makes. Doing that against a real server needs
the server's cooperation; a fake answer needs nothing.

Playwright intercepts calls natively with `page.route`, and reports every
response and failure as page events. On Selenium the usual answer was
selenium-wire, a proxy, which is no longer maintained and needs its own
certificate to see HTTPS. Selenium 4.54's WebDriver BiDi network module
intercepts requests in the browser (`add_request_handler`), can answer them
(`provide_response`) or fail them, and reports every response, with no proxy.

## Decision

`ui.network` gives one API on both backends: `fake()` answers matching calls
with a status, JSON or other body, headers and an optional delay, or fails
them; `calls()` and `failed()` list what the page did; `expect()` waits for a
call made inside a `with` block.

On Playwright it routes with a URL predicate, so both backends match URLs the
same way, and delays with `page.wait_for_timeout`, which keeps the page
running while the answer waits. On Selenium it uses one BiDi request handler;
each event runs in its own thread, so a delay is a plain sleep and other calls
continue. Calls are recorded from page events (Playwright) and BiDi
`response_completed` and `fetch_error` events (Selenium). Faked calls are
recorded when they are answered and not again when the browser reports them.

URL patterns: a pattern starting with `/` matches the path on any site, other
strings are Playwright-style globs, and regular expressions are searched for.
The query string is ignored unless the pattern has a `?`, since tests rarely
care about paging or cache-busting parameters.

Answers to calls from another origin get CORS headers, and a CORS preflight
for a faked URL is answered, so a fake works for an API on another domain.

## Consequences

- No new dependency, and no proxy or certificate on either backend.
- Once a fake is set, every call is checked against it in Python. That costs
  a little time per call, only in tests that fake something.
- BiDi doesn't expose the body a page sends at the request phase, so the
  request body is recorded on Playwright only.
- Recording starts at the first use of `ui.network`, so it costs nothing in
  tests that don't use it.

# 0018. Check observability from the page load, and meter AI cost in the tests

- Status: Accepted
- Date: 2026-11-28

## Context

ADR 0005 named observability and AI cost as categories, and 2.0 reported them
as skipped. Both are non-functional requirements teams care about and rarely
test: whether a failure a user reports can be found in the logs, and what an
LLM feature costs before the bill arrives.

What we weighed (checked 2026-11-28):

- The W3C Trace Context recommendation defines `traceparent` for requests;
  the `traceresponse` response header and `X-Request-ID` are the common ways
  a server names a request. Clouds and CDNs add their own ids.
- A page load already sees every request and response, so these can be read
  from the same load as the other checks.
- The official model SDKs (OpenAI, Anthropic, Google, Mistral and others)
  send through httpx; most other clients use requests. Their JSON responses
  report token usage in a few shapes (`prompt_tokens`/`completion_tokens`,
  `input_tokens`/`output_tokens`, `usageMetadata`).
- Prices change often and differ by plan and region; a built-in price list
  would be wrong soon after release.
- A model API called from the browser needs its key in the page.

## Decision

Two page checks join the four built in, from the same load:

- `observability` (gate = false: it warns, never fails) looks for a request
  id header on the page's response and on its own API's responses (same
  site, fetch or XHR), and for `traceparent` on those calls. Only header
  names are recorded.
- `ai-cost` fails when the page calls a known model API host from the
  browser.

With `--qa-nfr`, httpx (sync and async) and requests are wrapped once per
process. During each test's setup and call, successful responses from model
API hosts (or `hosts` the user lists) are recorded as provider, model, token
counts and a request fingerprint, and travel to the controller in the test's
`user_properties`, so xdist works. The run gets one `ai-cost` check: totals
always; `budget_usd` (needs `prices`) fails; `tokens_per_test`, repeated
identical requests and unpriced models warn. No calls, no check.

## Consequences

- Nothing to add to tests, and no prompt or key in the report.
- Calls from other processes and streamed token counts aren't measured, and
  the guide says so.
- Observability warns on pages without request ids, local ones included,
  which under the `release` profile fails. That is the point of `release`.

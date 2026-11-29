# 0022. Hand-written API tests on httpx, checked against the spec

- Status: Accepted
- Date: 2026-11-29

## Context

1.x had `ApiTester`, a thin layer over `requests` that left every check to the
test. 2.0 replaced it with fuzzing from the spec (ADR 0014), which finds what
no one thought to try but cannot follow a known flow, such as creating an
order and reading it back. Teams moving from 1.x had nowhere to put those
tests except plain `requests` calls, with no timing, no spec checks and no
place in the report.

What we weighed (measured 2026-11-28 in a development container, Python 3.13;
see the project's stack comparison for API testing and visual comparison):

- Client cost per request against a local server: urllib3 277 µs, httpx
  321 µs, niquests 463 µs, requests 610 µs, Playwright's APIRequestContext
  1,168 µs. A Rust client (pyreqwest) was 92 µs, but on a real API the network
  and the server take milliseconds, so the client is not what a test waits
  on. httpx is already a test dependency (ADR 0018 meters model calls made
  through it), calls WSGI and ASGI apps in-process with no server, and its
  API is familiar.
- Response schema validation: jsonschema-rs 28 µs per response,
  fastjsonschema 315 µs, pydantic 290 µs, jsonschema 5.6 ms. jsonschema-rs
  already comes with Schemathesis, so the `api` extra gains no new native
  wheel.
- Checking every response against the spec, rather than only when a test asks,
  turns each hand-written test into a contract test for free. A spec that is
  wrong then fails tests, which is the point: the spec is what clients are
  built from.

## Decision

The `api` fixture is an httpx client built from `[tool.prodigyqa.api]`, the
same settings fuzzing uses: `base_url` or an in-process `app`, and `headers`
with `${NAME}` read from the environment.

- When `specs` names an OpenAPI 3.0 or 3.1 spec, it is loaded once per run and
  every response is matched to its operation and checked: the status code must
  be documented, and a JSON body must match the documented schema. A response
  that breaks the spec raises at the call, naming the operation and the
  reason. A call to a path the spec doesn't list only warns.
- Every call is timed. Each test that uses the fixture adds an `api-contract`
  check (functional) and a non-gating `api-latency` check (performance, held
  to `api_response_ms`) to the report, with the calls as evidence. Query
  strings stay out of the report, since they can carry tokens.
- Responses have chaining assertions: `expect_status`, `expect_json` (a subset
  match), `expect_schema` and `expect_faster_than`.
- `api.login_from(ui)` copies the browser's cookies, so an API test can act as
  the user a page test signed in as.
- The `api` extra now lists httpx and jsonschema-rs, alongside Schemathesis.

## Consequences

- 1.x `ApiTester` users have a direct replacement that also checks the spec.
- GraphQL specs are fuzzed but not used to check hand-written calls; the
  fixture skips them.
- A Rust HTTP client stays out: it would add a native wheel to save
  microseconds that a network call hides. The choice can be revisited with the
  optional Rust core planned for the visual check.

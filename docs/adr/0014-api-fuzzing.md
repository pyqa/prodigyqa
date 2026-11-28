# 0014. Fuzz APIs from their spec with Schemathesis, safe methods first

- Status: Accepted
- Date: 2026-11-28

## Context

Most teams that use prodigyqa ship an HTTP API next to their pages. The
strategy's API track asks for the same thing the page and MCP checks give: one
command, every NFR, one report, with nothing to write first. An API spec
(OpenAPI or GraphQL) already says what every operation takes and returns, so
requests can be generated from it rather than written by hand.

What public sources say (checked 2026-11-28):

- Schemathesis generates requests from OpenAPI and GraphQL specs and checks
  responses for server errors, schema violations, undocumented status codes,
  accepted invalid input, rejected valid input, missing authentication and
  object-level authorization. Its CI guide runs it through its command line
  (via `uvx`, Docker or a GitHub Action), with these exit codes: 0 passed,
  1 a check failed, 2 could not run (including a run that tested nothing).
  It writes a JSON run report and a JUnit file, and passes tokens as
  `headers = { Authorization = "Bearer ${API_TOKEN}" }` in `schemathesis.toml`.
  It advises checking `operations.tested` so a run that tested nothing is not
  read as a pass.
- The OWASP API Security Top 10 (2023) lists broken object level
  authorization (API1) and broken authentication (API2) first.
- MDN's glossary, following RFC 9110's definition of safe methods, lists
  `GET`, `HEAD` and `OPTIONS` as safe: sending them does not ask the server to
  change anything.

We tried Schemathesis 4.34 on a small WSGI API with known bugs (in
`tests/apis/shop.py`). With `--max-time`, fuzzing repeats until the time is
spent; without it, each operation stops after its examples, in about a
second, and still found every bug once `--continue-on-failure` kept it testing
an operation after its first failure.

## Decision

`prodigyqa check --api SPEC`, `--qa-api SPEC` in pytest, and `specs` in
`[tool.prodigyqa.api]` fuzz an API with Schemathesis, run as its own process
through its documented command line: `python -m schemathesis.cli run`. We
read its JSON report for the verdict, severities and warnings, and its JUnit
file for each failure's detail and `curl` line. We don't import its engine,
whose internals are not a public interface.

The failures become four checks, by quality attribute: `api-server-errors`
(ST101, ST102), `api-auth` (ST401, ST402), `api-latency` (ST112, from
`--max-response-time` set to `api_response_ms`; it only warns) and
`api-conformance` (every other code). Schemathesis's severities map to ours
(critical, high, medium, low to critical, serious, moderate, minor). A check
fails on a finding of serious or worse and warns otherwise. A run that could
not load the spec, or tested nothing, is one `errored` `api-fuzz` check with
the reason; operations that errored part-way are a warning that names them.

Defaults, chosen so the engineer has nothing to set up and nothing to fear:

- Only `GET`, `HEAD` and `OPTIONS` are sent unless `methods` allows more.
- No time budget: the run stops when each operation has had its examples.
  `max_time_s` turns on longer fuzzing for nightly runs.
- `--continue-on-failure`, so one run shows every problem.
- Headers go in a temporary `schemathesis.toml` with `${NAME}` kept as
  written. Schemathesis reads the value from the environment, so a token is
  never in an argument, the process list or the report. A missing variable
  stops the run before it starts.
- `app = "module:attr"` tests a WSGI or ASGI app in-process, with no server.

## Consequences

- An API is checked with one line of config, in the same report and verdict
  as tests, pages and MCP servers.
- Fuzzing a shared environment can't create, change or delete data unless the
  engineer allows other methods.
- We depend on Schemathesis's report formats, which are versioned with it. The
  `api` extra pins a minimum version, and the parser falls back to the JSON
  report when the JUnit file is missing or can't be read.
- Running a process costs about half a second per spec, and buys the time
  limit and isolation of ADR 0012.
- Stateful testing (links between operations) runs when the spec has links,
  as Schemathesis decides. Finding a spec automatically, and a baseline of
  accepted failures, are not built yet.

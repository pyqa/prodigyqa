---
title: "API testing with OpenAPI contract checks"
description: "Fuzz a REST or GraphQL API from its OpenAPI or GraphQL spec, and write pytest API tests with an httpx client whose every response is checked against the spec."
---

# Testing APIs

One command sends generated requests to every operation in your OpenAPI or
GraphQL spec and checks every response:

```bash
pip install 'prodigyqa[api]'

prodigyqa check --api http://localhost:8000/openapi.json
```

The requests come from [Schemathesis](https://schemathesis.readthedocs.io/):
valid ones that should work, and invalid ones that should be refused. It runs
until each operation has had its examples, which takes seconds on most APIs.

## The four checks

| Check | Category | Fails on | Warns on |
| --- | --- | --- | --- |
| `api-server-errors` | reliability | A 5xx answer to any request | |
| `api-auth` | security | An operation that accepts missing or made-up credentials, or another user's object | Operations that refused every request, so they were barely tested |
| `api-conformance` | functional | A response that breaks the spec's schema | Undocumented status codes, invalid input accepted, valid input rejected, wrong content types and headers |
| `api-latency` | performance | | A response slower than `api_response_ms` (1000 ms) |

Every finding names the operation and gives a `curl` line that reproduces it.
A finding's code (such as `ST108`) is Schemathesis's: `st explain ST108` says
what it means. `api-auth` covers the first two of the
[OWASP API Security Top 10](https://owasp.org/www-project-api-security/):
broken object level authorization and broken authentication.

An API that is down, or a spec that won't load, is one `errored` check named
`api-fuzz` with the reason.

## Safe by default

Only `GET`, `HEAD` and `OPTIONS` requests are sent, so fuzzing a shared
environment never creates, changes or deletes data. (One check also sends
`TRACE`, to see that methods the spec doesn't list are refused.) To test the
rest, allow them, against an environment you can reset:

```toml
[tool.prodigyqa.api]
methods = ["*"]
```

## Credentials

Write secrets as `${NAME}`. The value comes from your environment, so it is
never in the config, on the command line or in the report:

```toml
[tool.prodigyqa.api]
specs = ["https://staging.example.com/openapi.json"]
headers = { Authorization = "Bearer ${API_TOKEN}" }
```

A missing variable stops the run before it starts and says which one. In CI,
set it from your secrets.

## Your app, with no server

Point `app` at your WSGI or ASGI app (FastAPI, Flask, Django, Starlette) and
prodigyqa imports it and tests it in-process. Specs are then paths on the app:

```toml
[tool.prodigyqa.api]
app = "myshop.main:app"
specs = ["/openapi.json"]
```

The module is imported from the config file's folder. A spec can also be a
file: give `base_url` to say where the API runs.

## In your test run

Put `specs` in `[tool.prodigyqa.api]` and the API is fuzzed in the same run
and report as your tests and pages:

```bash
prodigyqa check --tests tests/
pytest --qa-nfr --qa-report=prodigyqa-report
pytest --qa-api http://localhost:8000/openapi.json
```

## Settings

| Key | Default | Does |
| --- | --- | --- |
| `specs` | `[]` | Specs to fuzz and check responses against: URLs, files, or paths on `app` |
| `base_url` | | Where the API is, when a spec is a file; what the `api` fixture calls |
| `app` | | A WSGI or ASGI app as `module:attribute`, tested in-process |
| `methods` | `["GET", "HEAD", "OPTIONS"]` | Methods to send; `["*"]` for all |
| `headers` | `{}` | Headers for every request, with `${NAME}` for secrets |
| `examples` | `50` | Generated requests per operation and phase |
| `max_time_s` | | Keep fuzzing for this long; useful for nightly runs |
| `ignore` | `[]` | Codes to leave out, such as `"ST103"` |

Schemathesis keeps the examples it found in `.hypothesis/` and
`.schemathesis/` next to where it runs, so a failure comes back on the next
run. Add both to `.gitignore`.

## Hand-written API tests

Fuzzing finds what no one thought to try. For the flows you do know, such as
create an order and read it back, write a test with the `api` fixture:

```python
def test_order(api):
    order = api.post("/orders", json={"item": 7}).expect_status(201).json()
    api.get(f"/orders/{order['id']}").expect_status(200).expect_json(item=7)
```

The fixture uses the same `[tool.prodigyqa.api]` settings as fuzzing: it calls
`base_url`, or your `app` in-process with no server, and sends `headers` with
`${NAME}` secrets read from the environment. It is an
[httpx](https://www.python-httpx.org/) client, so `params`, `json`, `data`,
`files` and `headers` work as they do there.

When `specs` names an OpenAPI spec, every response is checked against it. A
status code the operation doesn't document, or a JSON body that breaks the
documented schema, fails the test at that call:

```text
GET /items/{item_id} answered 200, which breaks the spec: body: "name" is a required property
```

Each test that uses the fixture adds two checks to the report:

| Check | Category | Fails on | Warns on |
| --- | --- | --- | --- |
| `api-contract` | functional | A response that breaks the spec | Calls to paths the spec doesn't list |
| `api-latency` | performance | | A call slower than `api_response_ms` (1000 ms) |

The responses have short assertions that say what was wrong, and return the
response so they chain:

| Method | Checks |
| --- | --- |
| `expect_status(200, 201)` | The status is one of these |
| `expect_json(name="item 7")` or `expect_json({...})` | The body contains these values; other keys may be there too |
| `expect_schema({...})` | The body matches a JSON Schema |
| `expect_faster_than(200)` | The call took under 200 ms |

To call an API as the user your browser test signed in as, copy the
browser's cookies with `api.login_from(ui)`.

## Why it works this way

Fuzzing: [ADR 0014](../adr/0014-api-fuzzing.md). Hand-written tests:
[ADR 0022](../adr/0022-api-fixture.md).

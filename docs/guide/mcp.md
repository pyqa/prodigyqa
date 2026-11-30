---
title: "Testing MCP servers"
description: "Test a Model Context Protocol server from Python: pin its tool contract, check spec conformance, run scenarios, measure latency and scan for tool poisoning."
---

# Testing MCP servers

One command checks an MCP server's contract, protocol conformance, behaviour,
latency and tool-poisoning surface, and writes one report:

```bash
pip install 'prodigyqa[mcp]'

prodigyqa check --mcp "uv run python server.py"     # a stdio server
prodigyqa check --mcp http://localhost:8000/mcp     # a Streamable HTTP server
```

The first run records the server's contract in `prodigyqa-contracts/` and
warns until you commit it. That's the only setup.

## The five gates

| Check | Fails on | Warns on |
| --- | --- | --- |
| `mcp-contract` | A tool, argument or output field removed; a new required argument; a narrowed type or enum; a tool that is no longer read-only or is now destructive | Changed descriptions; new tools, optional arguments and fields; no approved contract yet |
| `mcp-conformance` | What the spec says a server MUST do: valid JSON Schema, `type: "object"` input schemas, structured output that matches `outputSchema`, refusing unknown tools, working listings and pagination; duplicate tool names | What it SHOULD do: tool names, descriptions, rejecting missing arguments, readable resources and prompts |
| `mcp-scenarios` | A scenario that doesn't return what it says | |
| `mcp-latency` | | p95 per tool over `mcp_call_p95_ms`, slowest listing over `mcp_list_ms` (both 1000 ms) |
| `mcp-tool-poisoning` | Instructions hidden in text the model reads: instruction tags, "ignore previous instructions", hiding things from the user, credential file paths, sending data to a URL, invisible Unicode | Long encoded blobs, a description that tells the model how to use another tool, tools that ask for secrets as arguments |

The probe never calls a tool that could change something. It lists, reads up
to three resources, gets prompts that take no arguments, calls a tool name
that can't exist, and sends missing arguments only to tools marked
`readOnlyHint: true`. The only other calls are your scenarios.

## Scenarios

Say what your tools must return in `mcp-scenarios.toml` next to your config:

```toml
[[scenario]]
name = "finds a note by any case"
tool = "search_notes"
arguments = { query = "MILK" }
repeat = 5                      # more calls, steadier p95
expect = { structured = { result = ["Buy milk"] }, max_ms = 500 }

[[scenario]]
name = "rejects a search without a query"
tool = "search_notes"
arguments = {}
expect = { error = true }
```

`expect` takes `error` (default `false`), `contains` (a string or a list),
`structured` (a subset: extra keys are fine) and `max_ms`.

## Changing the contract

When a change is intended, approve it and commit the file:

```bash
prodigyqa check --mcp "uv run python server.py" --update-contract
git add prodigyqa-contracts/
```

A changed description warns even though it breaks nothing. The model reads
descriptions, and a description that changes after approval is how a "rug
pull" works, so the diff is worth a look in review.

## In pytest

The `mcp_server` fixture is a connected, synchronous client:

```python
def test_search_is_case_insensitive(mcp_server):
    call = mcp_server.call("search_notes", query="dentist")
    assert call.ok
    assert call.structured == {"result": ["Book the dentist"]}
```

`call()` never raises for a tool error: check `call.ok`, `call.text`,
`call.structured` and `call.duration_ms`. `tools()`, `resources()`,
`prompts()`, `read(uri)` and `prompt(name)` cover the rest, and
`server_log()` shows what a stdio server wrote to stderr.

The fixture uses `--qa-mcp TARGET`, then `qa_mcp` in your ini file, then
`servers` in `[tool.prodigyqa.mcp]`. To add the five gates to the same report,
pass `--qa-mcp`, or `--qa-nfr` when the servers are in your config:

```bash
pytest --qa-mcp "uv run python server.py" --qa-report=prodigyqa-report
prodigyqa check --tests tests/      # config servers, your tests, one report
```

## Configuration

```toml
[tool.prodigyqa.mcp]
servers = ["uv run python server.py"]  # commands run from this file's directory
scenarios = "mcp-scenarios.toml"       # the default when the file exists
contracts = "prodigyqa-contracts"
env = ["API_BASE_URL"]                 # names only; values come from your environment
ignore = ["encoded-blob"]              # tool-poisoning rules to silence

[tool.prodigyqa.thresholds]
mcp_call_p95_ms = 1000
mcp_list_ms = 1000
```

A stdio server gets only the MCP SDK's safe environment variables (such as
`PATH` and `HOME`) plus the names in `env`. That keeps your shell's secrets
away from servers you are only testing.

## Limits

- The poisoning scan finds known patterns. It is not a guarantee, so keep the
  contract committed and review description changes.
- Conformance is checked natively over any transport, as a subset of the spec.
  The official `@modelcontextprotocol/conformance` suite runs on Node and
  connects by URL; run it too if you want its full coverage.
- Latency from one run is a regression signal, not a benchmark.

Why it works this way: [ADR 0011](../adr/0011-mcp-server-testing.md).

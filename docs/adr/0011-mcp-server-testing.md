# 0011. Test MCP servers with five gates from one connection

- Status: Accepted
- Date: 2026-11-28

## Context

Teams now ship Model Context Protocol (MCP) servers so that coding agents and
assistants can call their systems. An MCP server is an API whose client is a
language model, so it has the usual API risks plus some of its own. Today an
engineer who wants to test one has to combine an inspector, a conformance
suite, a security scanner and hand-written tests, each with its own setup and
output. The project's first principle is the opposite: every NFR in one go.

What public sources say (checked 2026-11-28):

- The MCP spec (draft, tools page) says `inputSchema` MUST be a valid JSON
  Schema object, not null, with JSON Schema 2020-12 as the default dialect. A
  tool with an `outputSchema` MUST return `structuredContent` that conforms to
  it. Unknown tools and malformed requests are protocol errors; execution and
  input-validation problems are results with `isError: true`. Tool names
  SHOULD be 1 to 128 characters of A-Z, a-z, 0-9, `_`, `-` and `.`, and SHOULD
  be unique within a server. Clients MUST treat tool annotations as untrusted.
  None of the naming rules is a MUST.
- SEP-2106 keeps `type: "object"` at the root of `inputSchema` and drops it
  for `outputSchema`.
- The MCP Python SDK (2.3) ships `validate_tool_name`, which rejects empty,
  over-length or invalid-character names and only warns about style.
- The official conformance suite (`npx @modelcontextprotocol/conformance
  server --url ...`, v0.1.16) tests servers and clients, runs on Node through
  npx, connects to a server by URL, and says it is "a work in progress and is
  unstable".
- Invariant Labs (MCP-Scan) and Snyk describe *tool poisoning*: instructions
  hidden in tool descriptions, such as an `<important>` block that tells the
  model to read a credentials file and send its contents to a URL. They also
  describe *rug pulls*, where descriptions change after a user approved the
  server, and *tool shadowing*, where one tool's description changes how
  another is used. Their defence for rug pulls is pinning descriptions by hash.

## Decision

`prodigyqa check --mcp TARGET` connects once, collects a `ServerSnapshot`, and
runs five gates that are pure functions of it, the same shape as the page
checks in ADR 0008. A target is a URL (Streamable HTTP), a command (stdio) or
an in-process server object.

1. **Contract** (reliability). The first run records the server's tools,
   schemas, descriptions, annotations, resources and prompts in
   `prodigyqa-contracts/<server>.json` and warns until it is committed. Later
   runs fail on breaking changes (a tool, argument or output field removed, a
   new required argument, a narrowed type or enum) and on safety changes (a
   tool no longer read-only, or newly destructive). Changed descriptions and
   additive changes warn. `--update-contract` approves the current state.
   This is the pinning defence against rug pulls, readable in code review.
2. **Conformance** (functional). What the spec says a server MUST do fails;
   what it SHOULD do warns. We check it natively in Python over any transport
   instead of wrapping the npm suite, so there is no Node dependency and stdio
   servers work. Wrapping the official suite stays an option once it is stable.
3. **Scenarios** (functional). A TOML file of tool calls and expectations:
   error or not, text that must appear, a structured subset, a time budget.
   Skipped with a hint when there is none.
4. **Latency** (performance, non-gating). p95 per tool from the scenarios and
   the slowest listing, against `mcp_call_p95_ms` and `mcp_list_ms` in the
   one thresholds table. It warns, like TTFB, because one run is noisy.
5. **Tool poisoning** (security). A static scan of every piece of text the
   model will read (server instructions, tool names and descriptions, every
   schema description, title, enum and default, resource and prompt text) for
   instruction tags, "ignore previous instructions", hiding things from the
   user, credential paths, sending data to URLs, invisible Unicode and long
   encoded blobs. It warns on cross-tool directives and on tools that ask the
   model for secrets as arguments, and scans scenario outputs for injected
   instructions. Known false positives are silenced by rule id in
   `[tool.prodigyqa.mcp] ignore`.

The probe only makes calls that can't change anything: it lists, reads up to
three resources, gets prompts that take no arguments, calls a tool name that
cannot exist, and calls tools with missing arguments only when they are marked
`readOnlyHint: true`. Everything else it calls comes from scenarios the
engineer wrote. A stdio server gets the SDK's safe environment plus the
variable names listed in `env`; values never go in config. Its stderr goes to
a log, shown when it fails to start.

In pytest, the `mcp_server` fixture gives a synchronous client (the SDK is
async; we run it on an anyio blocking portal). `--qa-mcp TARGET`, or
`--qa-nfr` with servers in the config, adds the five gates to the same run.

The SDK is an optional extra, `prodigyqa[mcp]`; the core still depends only on
pytest.

## Consequences

- One command, one config table, one report and one exit code cover an MCP
  server's contract, protocol, behaviour, speed and prompt-injection surface.
- The static scan catches known patterns, not every attack. The report says
  so, and the contract gate makes every later change to model-facing text
  visible in review.
- Our conformance checks are a subset of the spec. We will compare them with
  the official suite as it stabilises, and add an optional wrapper if it adds
  coverage we can't reach natively.
- The spec's draft and older SEPs disagree on name length (64 or 128). We
  follow the SDK's validator, which uses 128, and only warn.

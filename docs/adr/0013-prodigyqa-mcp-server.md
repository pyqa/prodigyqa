# 0013. Serve prodigyqa to coding agents over MCP

- Status: Accepted
- Date: 2026-11-28

## Context

Coding agents now change most of the code they touch and then need to know
whether it still works. They can run `pytest` in a shell, but then they read
pages of terminal output, guess which line matters, and often don't run the
non-functional checks at all. The strategy's aim is that an agent over MCP
gets exactly what a person gets from `prodigyqa check`: the same verdict, the
same report, every NFR at once.

What public sources say (checked 2026-11-28):

- The MCP spec (tools page): a tool with an `outputSchema` MUST return
  `structuredContent` that conforms to it, and SHOULD also return it as text.
  Problems running a tool are results with `isError: true` and a message the
  model can act on; unknown tools and malformed requests are protocol errors.
  Clients MUST treat annotations such as `readOnlyHint` as untrusted hints.
- Block's playbook for MCP servers: design tools around the user's workflow,
  not around an API; treat tool names, descriptions and parameters as prompts;
  keep each tool to one risk level (read-only or not), so permission settings
  stay simple; check the size of what a tool returns and cut or page it, with
  a note on how to get the rest; write errors that tell the agent how to
  recover.
- mcp-pytest-runner (an open-source pytest MCP server) exposes discovery and
  execution with node ids, markers, keywords and a timeout, and treats pytest
  exit codes 0, 1 and 5 as normal results, not errors.

## Decision

`prodigyqa mcp` runs an MCP server over stdio for the project around the
current directory (or `--project DIR`). It has four tools, shaped around the
loop an agent follows (change, run, look, fix, run again):

| Tool | Does | Annotations |
| --- | --- | --- |
| `run_tests` | Runs pytest (all tests, or paths, `-k`, `-m`, last failed) and returns the verdict, counts and up to 10 failures | not read-only, not destructive |
| `check` | Runs `prodigyqa check` on pages, the config's MCP servers and named tests | not read-only, not destructive, open world |
| `list_failures` | Pages through what needs attention in the latest run | read-only |
| `get_failure` | One check in full: message, hint, findings, evidence (the traceback), how to rerun it | read-only |

Every tool returns structured content with an output schema. A failing test is
a normal result; `isError` is kept for things the agent must change, such as
a path outside the project, and each message says what to do instead. Long
text is cut from the front, keeping the end, where the error is. The server's
`instructions` tell the agent to fix the code under test rather than weaken or
delete an assertion.

Each run goes through the executor interface (ADR 0012) as a new process, so
the tests see the code as it is on disk. Runs happen one at a time. Results go
to the project's report directory, so a person can open the same
`report.html`, and `list_failures` reads the latest `results.json` even when a
person made it.

Guards, because the server takes input from a model:

- Arguments are an argv list, never a shell string.
- Test paths must exist inside the project, and nothing that starts with `-`
  is accepted as a path, so an agent can't pass `-p` to load a plugin or
  `--rootdir` to escape the project.
- `check` accepts only `http://` and `https://` URLs, and runs only the MCP
  servers in the config: the agent can't make it start an arbitrary command.
- Every run has a time limit (default 10 minutes for tests, 15 for `check`,
  at most an hour) and is stopped with all its children when it runs out.
- prodigyqa's own five MCP gates (ADR 0011) run on this server in its test
  suite, so its contract, conformance and tool descriptions are checked like
  anyone else's.

The strategy listed `get_trace` and `propose_fix`. `get_failure` covers the
first: it returns every piece of evidence, including trace files when a test
records them. `propose_fix` waits for the assertion guard (strategy item 13).
Without it, the tool would only apply a patch the agent wrote, which agents
can already do; with it, the tool can refuse a fix that weakens a check.

## Consequences

- One line in an agent's MCP config gives it the tests and every NFR, with
  answers sized for a model rather than a terminal.
- The agent can run tests but can't run arbitrary commands through this
  server, or anything outside the project.
- Tests still run with the engineer's environment, so they can do whatever
  the engineer's tests can do. Sandboxed executors are how that gets narrower.
- Only the latest run's files are on disk; older runs are not kept.

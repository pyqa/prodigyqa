---
title: "Testing with coding agents over MCP"
description: "Let Claude Code, Cursor or VS Code run your tests and every NFR check through the prodigyqa MCP server, then read what failed in the same report."
---

# Coding agents

`prodigyqa mcp` lets a coding agent run your tests and every NFR check, and
read what failed, through the Model Context Protocol. It gets the same
verdict and report you do.

```bash
pip install 'prodigyqa[mcp]'
```

Then add one server to your agent. Commit the file so the whole team gets it.

=== "Claude Code"

    ```bash
    claude mcp add --scope project prodigyqa -- uv run prodigyqa mcp
    ```

    Or write `.mcp.json` in the project root yourself:

    ```json
    {"mcpServers": {"prodigyqa": {"command": "uv", "args": ["run", "prodigyqa", "mcp"]}}}
    ```

=== "Cursor"

    `.cursor/mcp.json`:

    ```json
    {"mcpServers": {"prodigyqa": {"command": "uv", "args": ["run", "prodigyqa", "mcp"]}}}
    ```

=== "VS Code"

    `.vscode/mcp.json`:

    ```json
    {"servers": {"prodigyqa": {"type": "stdio", "command": "uv", "args": ["run", "prodigyqa", "mcp"]}}}
    ```

Without uv, use `prodigyqa` as the command with `["mcp"]` as the arguments, from
the environment your tests run in.

## The four tools

| Tool | What the agent gets |
| --- | --- |
| `run_tests` | The verdict, counts and up to 10 failures. Takes `paths` (files, folders or node ids), `keyword` (`-k`), `marker` (`-m`), `last_failed` and `timeout_s`. |
| `check` | `prodigyqa check` with one verdict: pages (`urls`, or `urls` from your config), the MCP servers and API specs in your config, any `tests`, and the project's files with `code=true`. With nothing given or configured, it checks the files. |
| `list_failures` | What needs attention in the latest run, most urgent first, 20 at a time. |
| `get_failure` | One check in full: message, hint, findings, the traceback and other evidence, and how to rerun it. |

The server tells the agent to run the tests after each change, read the
failure, fix the code under test, and never weaken or delete an assertion to
make a run pass.

## What it can't do

- Run anything but pytest and `prodigyqa check`. Arguments never go through a
  shell.
- Reach outside the project: test paths must exist inside it, and nothing that
  looks like a pytest option (`-p`, `--rootdir=...`) is taken as a path.
- Start other MCP servers: `check` only tests the servers in
  `[tool.prodigyqa.mcp] servers`.
- Run forever: each run stops at its time limit (10 minutes for tests and 15
  for `check` by default, an hour at most), with everything it started.

Your tests still run with your environment, so they can do whatever they can
do when you run them.

## How it runs

Each call is a new process, so the tests see the code as it is on disk after
the agent's last edit. Runs happen one at a time, and the report goes to your
report folder (`prodigyqa-report` by default), so you can open the same
`report.html` the agent saw. `list_failures` and `get_failure` read the latest
`results.json` there, including one from a run you started yourself.

Why it works this way: [ADR 0012](../adr/0012-executor-interface.md) and
[ADR 0013](../adr/0013-prodigyqa-mcp-server.md).

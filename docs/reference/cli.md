---
title: "CLI and results.json reference"
description: "Every prodigyqa check option, the exit codes and the results.json schema for scripts, CI and coding agents."
---

# CLI and results reference

## `prodigyqa check`

```text
prodigyqa check [URL ...] [--tests PATH] [--crawl] [--mcp TARGET] [--api SPEC]
                [--code [DIR]] [--compare EXPECTED ACTUAL]
                [--update-contract] [--update-baselines]
                [--profile {default,release}] [--report DIR]
                [--browser {chromium,firefox,webkit}] [--backend {playwright,selenium}]
                [--executor NAME] [--json]
```

| Exit code | Means |
| --- | --- |
| 0 | passed, or passed with warnings under the default profile |
| 1 | a gate failed, a check errored, or a test failed |
| 2 | usage or setup problem, with the fix on stderr (bad config, browser not installed) |
| 3 | internal error in prodigyqa; please report it |

With no URL, `--tests` or `--mcp`, the URLs come from `urls` and the MCP
servers from `[tool.prodigyqa.mcp] servers` in
[configuration](../guide/config.md). `--mcp` takes a URL (Streamable HTTP) or
a command (stdio) and is repeatable; see [Testing MCP servers](../guide/mcp.md).
A server that can't be reached is one `errored` check named `mcp-server`, with
what the server wrote to stderr.

`--api` takes an OpenAPI or GraphQL spec, as a URL or a file, and is
repeatable; with none, the specs come from `[tool.prodigyqa.api] specs`. It
needs `prodigyqa[api]`; see [Fuzzing APIs](../guide/api.md). A spec that won't
load, or a run that tested nothing, is one `errored` check named `api-fuzz`.

`--code` checks the project's files with no app running, in DIR or here; see
[Checking the project's files](../guide/code.md). With no URL, `--tests`,
`--mcp` or `--api`, and nothing in the config to check, `prodigyqa check`
runs these on the project the config is in, or the current folder.

`--crawl` also checks the pages each URL links to on the same site, then a
`broken-links` and a `spelling` check; see [Crawling a site](../guide/crawl.md).
`--compare` compares two data files and is repeatable; see
[Data](../guide/data.md). `--update-baselines` approves how the pages look now
as the visual baselines; see [Visual checks](../guide/visual.md).
`--backend selenium` loads the URLs and runs the tests through Selenium; see
[Selenium and Grids](../guide/selenium.md). `--executor NAME` runs the whole
check somewhere else, such as `docker`, and `--executor none` runs it here even
when the config names one; see [Where checks run](../guide/executors.md).

## `prodigyqa mcp`

```text
prodigyqa mcp [--project DIR]
```

Runs prodigyqa as an MCP server over stdio, for a coding agent, until the
client disconnects. `--project` defaults to the project around the current
directory (the one with `[tool.prodigyqa]` or `prodigyqa.toml`). Needs
`prodigyqa[mcp]`. See [Coding agents](../guide/agents.md) for the tools.

## `results.json`

```json
{
  "schema_version": "1",
  "target": "https://shop.example/",
  "profile": "default",
  "verdict": "failed",
  "summary": {"errored": 0, "failed": 1, "warned": 1, "passed": 2, "skipped": 3},
  "checks": [
    {
      "name": "accessibility",
      "category": "accessibility",
      "status": "failed",
      "target": "https://shop.example/",
      "message": "1 problem(s)",
      "hint": "...",
      "gate": true,
      "metrics": {"violations": 1, "rules_passed": 41},
      "findings": [
        {"rule": "image-alt", "message": "Images must have alternative text",
         "severity": "critical", "where": "img.hero", "help_url": "https://...", "hint": ""}
      ],
      "evidence": [],
      "duration_s": 1.2
    }
  ]
}
```

Statuses are `errored`, `failed`, `warned`, `passed` and `skipped`; categories
are `functional`, `performance`, `accessibility`, `security`, `reliability`,
`observability`, `visual`, `ai-cost` and `content`. A newer `schema_version`
than your prodigyqa understands is refused with "Upgrade prodigyqa".

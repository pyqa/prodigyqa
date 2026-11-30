---
title: "Examples: browser, API, MCP and NFR tests in Python"
description: "Runnable prodigyqa examples: pytest browser tests, locator files, accessibility and performance checks, MCP server tests, API fuzzing and project file checks."
---

# Examples

Each example shows one thing and runs on its own against a demo shop served
from `examples/site/`, so nothing needs the internet. Get them by cloning the
repository:

```bash
git clone https://github.com/pyqa/prodigyqa.git && cd prodigyqa
pip install 'prodigyqa[ui]' && playwright install chromium
pytest examples --qa-report=prodigyqa-report
```

| Example | Shows | Needs | Run it |
| --- | --- | --- | --- |
| [`reporting/`](https://github.com/pyqa/prodigyqa/tree/master/examples/reporting) | Evidence and your own checks in one report | `nothing extra` | `pytest examples/reporting --qa-report=prodigyqa-report` |
| [`ui/`](https://github.com/pyqa/prodigyqa/tree/master/examples/ui) | Browser tests with readable locators | `prodigyqa[ui]` | `pytest examples/ui` |
| [`locators/`](https://github.com/pyqa/prodigyqa/tree/master/examples/locators) | Named locators from a file: `ui["login.email"]` | `prodigyqa[ui]` | `pytest examples/locators` |
| [`nfr/`](https://github.com/pyqa/prodigyqa/tree/master/examples/nfr) | Every NFR in one command | `prodigyqa[ui]` | `prodigyqa check --tests examples/ui` |
| [`mcp/`](https://github.com/pyqa/prodigyqa/tree/master/examples/mcp) | Test an MCP server: five gates and the `mcp_server` fixture | `prodigyqa[mcp]` | `prodigyqa check --tests examples/mcp` |
| [`api/`](https://github.com/pyqa/prodigyqa/tree/master/examples/api) | Fuzz an API from its OpenAPI spec, in-process | `prodigyqa[api]` | `cd examples/api && prodigyqa check` |
| [`code/`](https://github.com/pyqa/prodigyqa/tree/master/examples/code) | Check a project's files with no app running | `prodigyqa[code]` | `cd examples/code && prodigyqa check` |

Every example writes to the same kind of report: open
`prodigyqa-report/report.html` after a run. See [reports](guide/reports.md)
for what each file holds.

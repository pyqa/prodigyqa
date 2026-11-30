---
title: "Configuration in pyproject.toml"
description: "Configure prodigyqa in pyproject.toml or prodigyqa.toml: URLs, profiles, thresholds, locator files, browsers and every check's settings."
---

# Configuration

Everything has a default, so most projects need none. When you do, it lives in
`pyproject.toml`, or in `prodigyqa.toml` with the same keys and no
`[tool.prodigyqa]` prefix:

```toml
[tool.prodigyqa]
urls = ["https://staging.example.com/"]   # what `prodigyqa check` checks with no URL
profile = "release"                       # warnings fail too
report = "prodigyqa-report"               # where reports go
locators = ["locators.toml"]              # locator files, relative to this file
backend = "playwright"                    # or "selenium", for the ui fixture and check URL

[tool.prodigyqa.thresholds]
lcp_ms = 2500            # Largest Contentful Paint gate
cls = 0.1                # Cumulative Layout Shift gate
ttfb_ms = 800            # time to first byte, warning
load_ms = 5000           # page load, warning
a11y_fail_impact = "serious"   # axe impact that fails: minor, moderate, serious, critical
mcp_call_p95_ms = 1000   # MCP tool call p95 from your scenarios, warning
mcp_list_ms = 1000       # slowest MCP listing, warning
api_response_ms = 1000   # slowest API response, fuzzing or api fixture, warning

[tool.prodigyqa.selenium]   # see "Selenium and Grids"
browser = "chrome"          # chrome, firefox or edge
headless = true
remote_url = ""             # a Selenium Grid; ${NAME} comes from your environment
timeout_s = 10              # how long actions and expect wait

[tool.prodigyqa.visual]     # see "Visual checks"
baselines = "prodigyqa-baselines"
tolerance = 0.001           # share of pixels that may change
threshold = 0.1             # how far a pixel's colour may move first
mask = ["#clock"]           # CSS selectors to leave out

[tool.prodigyqa.executor]   # see "Where checks run"; having it runs every check there
name = "docker"             # local, docker, or one a plugin adds
image = "ghcr.io/acme/shop-tests:1.4"
env = ["SHOP_TOKEN"]        # passed in by name
timeout_s = 1800            # for the whole run

[tool.prodigyqa.mcp]     # see "Testing MCP servers"
servers = ["uv run python server.py"]   # commands run from this file's directory
scenarios = "mcp-scenarios.toml"
contracts = "prodigyqa-contracts"
env = ["API_BASE_URL"]   # extra variables a stdio server may see, by name
ignore = []              # tool-poisoning rule ids to silence

[tool.prodigyqa.api]     # see "Fuzzing APIs"
specs = ["https://staging.example.com/openapi.json"]
headers = { Authorization = "Bearer ${API_TOKEN}" }   # ${NAME} comes from your environment
methods = ["GET", "HEAD", "OPTIONS"]                  # the default; ["*"] sends all

[tool.prodigyqa.code]    # see "Checking the project's files"
exclude = ["tests/fixtures/*"]       # files not to read
ignore = ["floating-image"]          # rule or advisory ids to leave out
skip = []                            # whole checks to leave out
live_markers = ["db-main.internal"]  # text only live config has; fails in test config

[tool.prodigyqa.crawl]   # see "Crawling a site"; having it turns crawling on
max_pages = 25
words = ["Acme"]         # words the spelling check accepts, or .txt files of them
exclude = ["/admin/*"]   # pages not to visit or follow

[tool.prodigyqa.ai]      # see "AI cost"
budget_usd = 0.50        # what the tests may spend on model calls; needs prices
tokens_per_test = 20000
prices = { "gpt-5-mini" = { input = 0.25, output = 2.00 } }   # USD per million tokens

[[tool.prodigyqa.data]]  # see "Comparing data"; one table per pair
expected = "tests/golden/orders.csv"
actual = "out/orders.csv"
key = "order_id"
```

An unknown key is an error that lists the valid ones.

## pytest options

| Option | ini setting | Does |
| --- | --- | --- |
| `--qa-report DIR` | `qa_report` | write the report to DIR |
| `--qa-profile release` | `qa_profile` | fail on warnings |
| `--qa-nfr` | `qa_nfr = true` | check every page the `ui` fixture opens, and the MCP servers and APIs in your config |
| `--qa-mcp TARGET` | `qa_mcp` (one per line) | run the five MCP gates on TARGET and give it to the `mcp_server` fixture |
| `--qa-api SPEC` | | fuzz the API that SPEC describes, with the settings in `[tool.prodigyqa.api]` |
| `--qa-backend selenium` | `qa_backend` | drive the `ui` fixture's browser with Selenium instead of Playwright |
| `--qa-update-contract` | | approve the MCP servers' current contract |
| `--qa-update-baselines` | | approve the screenshots `visual.check()` takes as the baselines |

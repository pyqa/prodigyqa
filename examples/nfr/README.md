# Check every NFR in one go

```bash
# One page: performance, accessibility, security and reliability.
prodigyqa check https://example.com

# Your tests, plus the same checks on every page they open.
prodigyqa check --tests examples/ui

# Both, one report. --json prints results for scripts and agents.
prodigyqa check https://example.com --tests examples/ui --json
```

The report opens on what needs your attention. Change the budgets in
`[tool.prodigyqa.thresholds]` (here, `examples/prodigyqa.toml`).

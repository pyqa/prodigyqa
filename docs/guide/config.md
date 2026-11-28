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

[tool.prodigyqa.thresholds]
lcp_ms = 2500            # Largest Contentful Paint gate
cls = 0.1                # Cumulative Layout Shift gate
ttfb_ms = 800            # time to first byte, warning
load_ms = 5000           # page load, warning
a11y_fail_impact = "serious"   # axe impact that fails: minor, moderate, serious, critical
```

An unknown key is an error that lists the valid ones.

## pytest options

| Option | ini setting | Does |
| --- | --- | --- |
| `--qa-report DIR` | `qa_report` | write the report to DIR |
| `--qa-profile release` | `qa_profile` | fail on warnings |
| `--qa-nfr` | `qa_nfr = true` | check every page the `ui` fixture opens |

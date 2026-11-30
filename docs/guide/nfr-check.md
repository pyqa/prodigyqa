---
title: "Accessibility, performance and security checks"
description: "One command checks each page for Core Web Vitals (LCP, CLS), WCAG 2.2 AA accessibility with axe-core, security headers, cookies and HTTPS, and page errors."
---

# The NFR check

`prodigyqa check` loads each page once and runs every check on that one load.

| Check | Fails when | Warns when |
| --- | --- | --- |
| Performance | LCP over 2.5 s, CLS over 0.1 | time to first byte over 800 ms, load over 5 s |
| Accessibility | a serious or critical axe-core violation (WCAG 2.2 AA rules) | a minor or moderate violation |
| Security | plain HTTP (not on localhost), mixed content, a cookie without `Secure` on HTTPS | a missing CSP, HSTS, `nosniff`, frame protection or Referrer-Policy; `SameSite=None`; a version in `Server` |
| Reliability | an uncaught page error, the page returning 4xx or 5xx, a 5xx request | a console error, a 4xx request, a failed request |
| Observability | never: it advises | no request id header on the page or its own API's responses; its API calls send no W3C `traceparent` |
| AI cost | the page calls a model API (OpenAI, Anthropic, Gemini and others) from the browser, which ships the key to every visitor | |

Defaults are the "good" thresholds of Google's Core Web Vitals and the OWASP
Secure Headers Project. Change them in [configuration](config.md).

## What it doesn't claim

- **INP** (Interaction to Next Paint) needs a real interaction, so a page load
  can't measure it. Every performance check says so.
- **Automated accessibility rules find part of WCAG.** Passing means no
  detectable violations; still test key flows with a keyboard and a screen
  reader.
- **Header checks are a baseline, not a security test.** Run a DAST scan before
  a release.
- **Observability is checked from the outside.** A request id and trace
  context mean a failure *can* be found; whether your logs and traces keep it
  is up to them. Request ids count from `traceresponse`, `X-Request-ID`,
  `X-Correlation-ID` and the ids that common clouds and CDNs add.
- **What tests spend on model calls** is a separate check; see
  [AI cost](ai-cost.md).
- **How the page looks** is checked once you approve baselines; until then
  the `visual` check shows as skipped. See [Visual checks](visual.md).

## Running it

```bash
prodigyqa check URL [URL ...]          # pages
prodigyqa check --tests PATH           # tests, plus every page they open
prodigyqa check URL --tests PATH       # both, one report
prodigyqa check URL --profile release  # warnings fail too
prodigyqa check URL --json             # results.json on stdout
```

Inside plain pytest, add `--qa-nfr` (or `qa_nfr = true` in your ini) to
check every page the `ui` fixture opens. When several tests open the same page,
the report keeps the worst result and lists the tests.

## What is recorded

Evidence is kept small and free of secrets: URLs without query strings, only
security headers, cookie names and flags but never values, the names of
request id headers but never the ids, and axe targets without page HTML.

## Adding your own check

A check is a function from a page visit to a result. Publish it in the
`prodigyqa.checks` entry point group and `prodigyqa check` runs it:

```toml
[project.entry-points."prodigyqa.checks"]
title = "my_checks:check_title"
```

```python
from prodigyqa.nfr import PageVisit, Thresholds
from prodigyqa.results import Category, CheckResult, Status


def check_title(visit: PageVisit, limits: Thresholds) -> CheckResult:
    ok = visit.status == 200
    return CheckResult(
        "page status",
        Category.RELIABILITY,
        Status.PASSED if ok else Status.FAILED,
        target=visit.url,
    )
```

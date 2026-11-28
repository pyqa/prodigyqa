# The NFR check

`prodigyqa check` loads each page once and runs every check on that one load.

| Check | Fails when | Warns when |
| --- | --- | --- |
| Performance | LCP over 2.5 s, CLS over 0.1 | time to first byte over 800 ms, load over 5 s |
| Accessibility | a serious or critical axe-core violation (WCAG 2.2 AA rules) | a minor or moderate violation |
| Security | plain HTTP (not on localhost), mixed content, a cookie without `Secure` on HTTPS | a missing CSP, HSTS, `nosniff`, frame protection or Referrer-Policy; `SameSite=None`; a version in `Server` |
| Reliability | an uncaught page error, the page returning 4xx or 5xx, a 5xx request | a console error, a 4xx request, a failed request |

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
- **Observability, visual and AI-cost checks** are planned for 2.0 beta. They
  show as skipped, so the report never implies coverage it doesn't have.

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
security headers, cookie names and flags but never values, and axe targets
without page HTML.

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

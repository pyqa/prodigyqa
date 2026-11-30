---
title: "HTML, JSON and JUnit test reports"
description: "prodigyqa writes a self-contained HTML report, a versioned results.json and JUnit XML for CI, and explains how each verdict is decided."
---

# Reports

`--qa-report=DIR` (or `prodigyqa check`) writes three files:

| File | For |
| --- | --- |
| `report.html` | people: opens on what needs attention, with a fix for each problem |
| `results.json` | scripts and agents: the full run, with a versioned schema |
| `junit.xml` | your CI's test view: one test suite per category |

The HTML file is self-contained: no JavaScript, no network requests, light
and dark themes, and status always shown in words, not colour alone. It's
safe to email or attach to a ticket.

## The verdict

Every check is errored, failed, warned, passed or skipped. The run's verdict:

- **failed** if any check failed or errored;
- **passed with warnings** if any warned (under `--qa-profile release`, warnings fail);
- **passed** otherwise.

A pytest run whose tests all pass still fails if an NFR gate failed.

## Adding evidence from a test

```python
def test_order(qa):
    qa.attach("order", data={"id": 42, "total": 9.99})
    qa.attach("receipt", path="receipt.png", kind="screenshot")  # inside the report directory
```

`qa.record(CheckResult(...))` adds a check of your own, such as an API
latency budget. It counts toward the verdict like any other.

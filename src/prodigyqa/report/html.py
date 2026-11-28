"""Render a run as one self-contained, accessible ``report.html``.

Design rules, all from the "engineer at ease" principle:

* The report opens on what needs action. Passing and skipped checks sit in a
  collapsed section at the bottom.
* Every problem carries a fix hint next to it.
* No JavaScript, no network requests and no external assets, so the file works
  offline, can be emailed, and can't leak anything when opened.
* Status is never shown by colour alone (WCAG 1.4.1): every badge has a word.
* Light and dark themes follow the reader's system setting.
"""

from __future__ import annotations

import json
from collections import defaultdict
from html import escape
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from prodigyqa.results import CheckResult, Evidence, Finding, Run, Status

_VERDICT_TEXT = {
    Status.PASSED: "Passed",
    Status.WARNED: "Passed with warnings",
    Status.FAILED: "Failed",
}

_STATUS_TEXT = {
    Status.ERRORED: "Error",
    Status.FAILED: "Failed",
    Status.WARNED: "Warning",
    Status.PASSED: "Passed",
    Status.SKIPPED: "Skipped",
}

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

_CSS = """
:root {
  color-scheme: light dark;
  --bg: #ffffff; --fg: #1b1f24; --muted: #57606a; --panel: #f6f8fa; --border: #d0d7de;
  --fail: #b42318; --fail-bg: #fef3f2; --warn: #8a4b00; --warn-bg: #fff8e6;
  --pass: #116329; --pass-bg: #eefbf1; --skip: #57606a; --skip-bg: #f2f4f7;
  --link: #0a58ca;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9da7b3; --panel: #161b22; --border: #30363d;
    --fail: #ff8b7e; --fail-bg: #2d1414; --warn: #f2c66d; --warn-bg: #2b2111;
    --pass: #6fdd8b; --pass-bg: #0f2918; --skip: #9da7b3; --skip-bg: #1c2128;
    --link: #79b8ff;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 64rem; margin: 0 auto; padding: 1.5rem 1rem 4rem; }
a { color: var(--link); }
h1 { font-size: 1.6rem; margin: 0 0 .25rem; }
h2 { font-size: 1.2rem; margin: 2rem 0 .75rem; }
h3 { font-size: 1.05rem; margin: 0; overflow-wrap: anywhere; }
.meta { color: var(--muted); margin: 0; font-size: .9rem; overflow-wrap: anywhere; }
.verdict { border-radius: .75rem; padding: 1rem 1.25rem; margin: 1rem 0; border: 1px solid; }
.verdict p { margin: 0; font-size: 1.35rem; font-weight: 650; }
.verdict.failed { color: var(--fail); background: var(--fail-bg); }
.verdict.warned { color: var(--warn); background: var(--warn-bg); }
.verdict.passed { color: var(--pass); background: var(--pass-bg); }
.counts { display: flex; flex-wrap: wrap; gap: .5rem; padding: 0; margin: 0; list-style: none; }
.counts li { background: var(--panel); border: 1px solid var(--border); border-radius: 999px;
  padding: .15rem .75rem; font-size: .9rem; }
.check { border: 1px solid var(--border); border-radius: .75rem; padding: 1rem 1.25rem;
  margin: 0 0 1rem; background: var(--bg); }
.check header { display: flex; flex-wrap: wrap; align-items: baseline; gap: .5rem; }
.badge { font-size: .8rem; font-weight: 650; border-radius: .35rem; padding: .05rem .5rem;
  border: 1px solid currentColor; white-space: nowrap; }
.badge.errored, .badge.failed { color: var(--fail); background: var(--fail-bg); }
.badge.warned { color: var(--warn); background: var(--warn-bg); }
.badge.passed { color: var(--pass); background: var(--pass-bg); }
.badge.skipped { color: var(--skip); background: var(--skip-bg); }
.category { color: var(--muted); font-size: .85rem; }
.message { margin: .5rem 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.hint { margin: .5rem 0 0; padding: .5rem .75rem; background: var(--panel);
  border-left: 3px solid var(--link); border-radius: .25rem; }
.findings { margin: .75rem 0 0; padding-left: 1.25rem; }
.findings li { margin: .35rem 0; }
.findings .where { color: var(--muted); font-size: .9rem; overflow-wrap: anywhere; }
table { border-collapse: collapse; margin: .75rem 0 0; font-size: .9rem; }
th, td { text-align: left; padding: .2rem .75rem .2rem 0; border-bottom: 1px solid var(--border); }
details { margin: .75rem 0 0; }
summary { cursor: pointer; }
pre { background: var(--panel); border: 1px solid var(--border); border-radius: .5rem;
  padding: .75rem; overflow-x: auto; font-size: .85rem; }
img { max-width: 100%; height: auto; border: 1px solid var(--border); border-radius: .5rem; }
.quiet { list-style: none; padding: 0; margin: .5rem 0 0; }
.quiet li { padding: .3rem 0; border-bottom: 1px solid var(--border); overflow-wrap: anywhere; }
footer { color: var(--muted); font-size: .85rem; margin-top: 3rem; }
:focus-visible { outline: 3px solid var(--link); outline-offset: 2px; }
"""


def _safe_url(url: str) -> str | None:
    """Return ``url`` only if it is http(s); reports never link to other schemes."""
    return url if urlsplit(url).scheme in {"http", "https"} else None


def _safe_relative_path(path: str) -> str | None:
    """Return ``path`` only if it stays inside the report directory."""
    pure = PurePosixPath(path.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts or urlsplit(path).scheme:
        return None
    return str(pure)


def _finding(f: Finding) -> str:
    parts = [f"<strong>{escape(f.severity.capitalize())}</strong> · <code>{escape(f.rule)}</code>"]
    parts.append(f": {escape(f.message)}")
    if f.where:
        parts.append(f'<br><span class="where">{escape(f.where)}</span>')
    if f.hint:
        parts.append(f"<br>Fix: {escape(f.hint)}")
    url = _safe_url(f.help_url) if f.help_url else None
    if url:
        parts.append(f' <a href="{escape(url)}">How to fix</a>')
    return f"<li>{''.join(parts)}</li>"


def _metrics(check: CheckResult) -> str:
    if not check.metrics:
        return ""
    rows = "".join(
        f"<tr><th scope='row'>{escape(k)}</th><td>{v:g}</td></tr>"
        for k, v in sorted(check.metrics.items())
    )
    return f"<table><caption class='meta'>Measured</caption>{rows}</table>"


def _evidence(items: list[Evidence]) -> str:
    if not items:
        return ""
    blocks: list[str] = []
    for item in items:
        label = escape(f"{item.name} ({item.kind})")
        path = _safe_relative_path(item.path) if item.path else None
        if path and PurePosixPath(path).suffix.lower() in _IMAGE_SUFFIXES:
            blocks.append(
                f"<figure><img src='{escape(path)}' alt='{label}' loading='lazy'>"
                f"<figcaption class='meta'>{label}</figcaption></figure>"
            )
        elif path:
            blocks.append(f"<p><a href='{escape(path)}'>{label}</a></p>")
        if item.data is not None:
            text = json.dumps(item.data, indent=2, ensure_ascii=False, default=str)
            blocks.append(f"<details><summary>{label}</summary><pre>{escape(text)}</pre></details>")
    return "<details><summary>Evidence</summary>" + "".join(blocks) + "</details>"


def _check_card(check: CheckResult, anchor: str) -> str:
    status = check.status.value
    title = escape(check.name)
    target = f"<p class='meta'>{escape(check.target)}</p>" if check.target else ""
    message = f"<p class='message'>{escape(check.message)}</p>" if check.message else ""
    hint = f"<p class='hint'><strong>Fix:</strong> {escape(check.hint)}</p>" if check.hint else ""
    findings = ""
    if check.findings:
        ordered = sorted(check.findings, key=lambda f: -f.severity.rank)
        findings = "<ul class='findings'>" + "".join(_finding(f) for f in ordered) + "</ul>"
    return (
        f"<article class='check' aria-labelledby='{anchor}'>"
        f"<header><span class='badge {status}'>{_STATUS_TEXT[check.status]}</span>"
        f"<h3 id='{anchor}'>{title}</h3>"
        f"<span class='category'>{escape(check.category.value)}</span></header>"
        f"{target}{message}{hint}{findings}{_metrics(check)}{_evidence(check.evidence)}"
        "</article>"
    )


def _quiet_list(checks: list[CheckResult]) -> str:
    by_category: dict[str, list[CheckResult]] = defaultdict(list)
    for check in checks:
        by_category[check.category.value].append(check)
    sections = []
    for category, items in sorted(by_category.items()):
        rows = "".join(
            f"<li><span class='badge {c.status.value}'>{_STATUS_TEXT[c.status]}</span> "
            f"{escape(c.name)}"
            + (f" <span class='meta'>{escape(c.target)}</span>" if c.target else "")
            + (f" · {escape(c.message)}" if c.message else "")
            + "</li>"
            for c in items
        )
        sections.append(f"<h3>{escape(category.capitalize())}</h3><ul class='quiet'>{rows}</ul>")
    return "".join(sections)


def render_html(run: Run) -> str:
    """Return the full HTML document for ``run``."""
    verdict = run.verdict
    attention = [c for c in run.sorted_checks() if c.needs_action]
    rest = [c for c in run.sorted_checks() if not c.needs_action]
    summary = run.summary
    counts = "".join(
        f"<li>{summary[s.value]} {_STATUS_TEXT[s].lower()}</li>" for s in Status if summary[s.value]
    )
    if not run.checks:
        counts = "<li>No checks ran</li>"

    if attention:
        attention_html = f"<h2>Needs your attention ({len(attention)})</h2>" + "".join(
            _check_card(c, f"check-{i}") for i, c in enumerate(attention, 1)
        )
    else:
        attention_html = "<h2>Needs your attention</h2><p>Nothing. Every check passed.</p>"

    rest_html = ""
    if rest:
        rest_html = (
            f"<details><summary><h2 style='display:inline'>Everything else ({len(rest)})</h2>"
            f"</summary>{_quiet_list(rest)}</details>"
        )

    env = ", ".join(f"{k} {v}" for k, v in sorted(run.environment.items()))
    title = f"prodigyqa: {_VERDICT_TEXT[verdict]}" + (f", {run.target}" if run.target else "")
    profile = "" if run.profile == "default" else f" · profile {escape(run.profile)}"
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<meta name='color-scheme' content='light dark'>"
        "<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; "
        "img-src 'self' data:; style-src 'unsafe-inline'\">"
        f"<title>{escape(title)}</title><style>{_CSS}</style></head><body><main>"
        "<h1>prodigyqa report</h1>"
        f"<p class='meta'>{escape(run.target or 'Test run')}{profile}</p>"
        f"<p class='meta'>Started {escape(run.started_at)}"
        + (f", finished {escape(run.finished_at)}" if run.finished_at else "")
        + "</p>"
        f"<section class='verdict {verdict.value}' aria-label='Verdict'>"
        f"<p>{_VERDICT_TEXT[verdict]}</p></section>"
        f"<ul class='counts' aria-label='Summary'>{counts}</ul>"
        f"{attention_html}{rest_html}"
        f"<footer><p>{escape(env)}</p>"
        "<p>Machine-readable copies: <a href='results.json'>results.json</a> · "
        "<a href='junit.xml'>junit.xml</a></p></footer>"
        "</main></body></html>\n"
    )

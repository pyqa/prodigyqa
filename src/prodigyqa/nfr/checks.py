"""The NFR checks: pure functions from a :class:`PageVisit` to check results.

Every check follows the same contract so the report reads the same way for
all of them:

* a hard gate the team should never ship past **fails**;
* something worth fixing that should not block a merge **warns**;
* anything that could not be measured is **skipped** with the reason, never
  silently passed.

Thresholds come from public, dated sources and can be overridden per project
in ``[tool.prodigyqa.thresholds]`` (see :mod:`prodigyqa.config`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields
from importlib.metadata import entry_points
from typing import Any

from prodigyqa.nfr.visit import PageVisit
from prodigyqa.results import Category, CheckResult, Evidence, Finding, Severity, Status

CheckFn = Callable[[PageVisit, "Thresholds"], CheckResult]
"""What a check is: evidence and thresholds in, one result out."""

ENTRY_POINT_GROUP = "prodigyqa.checks"
"""Third-party packages add checks by exposing a :data:`CheckFn` here."""

WCAG_TAGS = ("wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa")
"""axe-core rule tags for WCAG 2.2 level AA, the level the EU Accessibility Act
and the US ADA Title II rule point to."""

_CWV_URL = "https://web.dev/articles/vitals"
_OWASP_HEADERS_URL = "https://owasp.org/www-project-secure-headers/"


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Gates and budgets. Defaults are the "good" Core Web Vitals thresholds."""

    lcp_ms: float = 2500.0
    """Largest Contentful Paint, gate. web.dev "good" threshold."""
    cls: float = 0.1
    """Cumulative Layout Shift, gate. web.dev "good" threshold."""
    ttfb_ms: float = 800.0
    """Time to First Byte, warning. web.dev "good" threshold."""
    load_ms: float = 5000.0
    """Load event end, warning. A loose budget that catches regressions."""
    a11y_fail_impact: str = "serious"
    """axe impact at or above which a violation fails rather than warns."""
    mcp_call_p95_ms: float = 1000.0
    """MCP tool call p95 from your scenarios, warning. A loose budget for agent loops."""
    mcp_list_ms: float = 1000.0
    """Slowest MCP ``*/list`` round trip, warning. Clients list on every connection."""
    api_response_ms: float = 1000.0
    """Slowest API response while fuzzing, warning. Measured to the response headers."""

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> Thresholds:
        """Build thresholds from config, rejecting unknown keys with the valid ones."""
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(values) - known)
        if unknown:
            msg = (
                f"Unknown threshold(s) {', '.join(unknown)}. "
                f"Valid keys: {', '.join(sorted(known))}."
            )
            raise ValueError(msg)
        if "a11y_fail_impact" in values:
            Severity(values["a11y_fail_impact"])  # raises with the bad value
        return cls(**values)


def _result(
    name: str,
    category: Category,
    visit: PageVisit,
    findings: list[Finding],
    *,
    fail_at: Severity,
    ok_message: str,
    metrics: dict[str, float] | None = None,
    hint: str = "",
) -> CheckResult:
    worst = max((f.severity.rank for f in findings), default=-1)
    if worst >= fail_at.rank:
        status = Status.FAILED
    elif findings and worst > Severity.INFO.rank:
        status = Status.WARNED
    else:
        status = Status.PASSED
    if findings:
        problems = [f for f in findings if f.severity is not Severity.INFO]
        message = f"{len(problems)} problem(s)" if problems else ok_message
    else:
        message = ok_message
    return CheckResult(
        name=name,
        category=category,
        status=status,
        target=visit.url,
        message=message,
        hint=hint if status is not Status.PASSED else "",
        metrics=metrics or {},
        findings=findings,
    )


def check_performance(visit: PageVisit, limits: Thresholds) -> CheckResult:
    """Gate on LCP and CLS; warn on slow first byte and slow load."""
    t = visit.timings
    if "lcp_ms" not in t and "cls" not in t:
        return CheckResult(
            "performance",
            Category.PERFORMANCE,
            Status.SKIPPED,
            target=visit.url,
            message="The browser reported no paint timings for this page.",
        )
    findings: list[Finding] = []
    gates = (
        ("lcp_ms", limits.lcp_ms, "Largest Contentful Paint", "ms"),
        ("cls", limits.cls, "Cumulative Layout Shift", ""),
    )
    for key, limit, label, unit in gates:
        if key in t and t[key] > limit:
            findings.append(
                Finding(
                    key,
                    f"{label} is {t[key]:g}{unit}, over the {limit:g}{unit} gate.",
                    Severity.SERIOUS,
                    hint="Check the report's largest element and layout shifts, "
                    "then preload or size them.",
                    help_url=_CWV_URL,
                )
            )
    budgets = (
        ("ttfb_ms", limits.ttfb_ms, "Time to first byte"),
        ("load_ms", limits.load_ms, "Page load"),
    )
    for key, limit, label in budgets:
        if key in t and t[key] > limit:
            findings.append(
                Finding(
                    key,
                    f"{label} is {t[key]:g}ms, over the {limit:g}ms budget.",
                    Severity.MODERATE,
                    hint="Look at server time and caching first.",
                    help_url=_CWV_URL,
                )
            )
    findings.append(
        Finding(
            "inp",
            "Interaction to Next Paint needs a real interaction, so a page load can't measure it.",
            Severity.INFO,
        )
    )
    return _result(
        "performance",
        Category.PERFORMANCE,
        visit,
        findings,
        fail_at=Severity.SERIOUS,
        ok_message="Within the Core Web Vitals gates.",
        metrics={k: round(v, 4) for k, v in t.items()},
        hint="Compare the measured timings with the budgets; slow servers and "
        "unsized images are the usual causes.",
    )


def _severity(impact: str) -> Severity:
    try:
        return Severity(impact)
    except ValueError:
        return Severity.MODERATE


def check_accessibility(visit: PageVisit, limits: Thresholds) -> CheckResult:
    """Run axe-core's WCAG 2.2 AA rules; serious and critical fail by default."""
    if visit.axe is None:
        return CheckResult(
            "accessibility",
            Category.ACCESSIBILITY,
            Status.SKIPPED if not visit.axe_error else Status.ERRORED,
            target=visit.url,
            message=visit.axe_error or "axe-core did not run on this page.",
            hint="Install the ui extra, or selenium on Selenium: pip install 'prodigyqa[ui]'."
            if not visit.axe_error
            else "",
        )
    findings: list[Finding] = []
    for violation in visit.axe.get("violations", []):
        impact = violation.get("impact") or "moderate"
        nodes = violation.get("nodes", [])
        targets = [", ".join(map(str, n.get("target", []))) for n in nodes[:3]]
        more = f" and {len(nodes) - 3} more" if len(nodes) > 3 else ""
        findings.append(
            Finding(
                str(violation.get("id", "axe")),
                str(violation.get("help", violation.get("description", ""))),
                _severity(impact),
                where="; ".join(targets) + more,
                help_url=str(violation.get("helpUrl", "")),
            )
        )
    passes = len(visit.axe.get("passes", []))
    return _result(
        "accessibility",
        Category.ACCESSIBILITY,
        visit,
        findings,
        fail_at=Severity(limits.a11y_fail_impact),
        ok_message=f"No WCAG 2.2 AA violations axe can detect ({passes} rules passed).",
        metrics={"violations": float(len(findings)), "rules_passed": float(passes)},
        hint="Automated rules find roughly a third of WCAG issues; keyboard-test key flows too.",
    )


def _header_findings(visit: PageVisit) -> list[Finding]:
    h = visit.headers
    wanted: list[tuple[bool, str, str, str]] = [
        (
            "content-security-policy" in h,
            "csp",
            "No Content-Security-Policy header.",
            "Start with default-src 'self' in report-only mode and tighten from there.",
        ),
        (
            "nosniff" in h.get("x-content-type-options", "").lower(),
            "nosniff",
            "X-Content-Type-Options is not nosniff.",
            "Send X-Content-Type-Options: nosniff.",
        ),
        (
            "x-frame-options" in h or "frame-ancestors" in h.get("content-security-policy", ""),
            "framing",
            "The page can be framed by any site (clickjacking).",
            "Send CSP frame-ancestors 'self', or X-Frame-Options: DENY.",
        ),
        (
            "referrer-policy" in h,
            "referrer-policy",
            "No Referrer-Policy header.",
            "Send Referrer-Policy: strict-origin-when-cross-origin.",
        ),
    ]
    if visit.is_https:
        wanted.append(
            (
                "strict-transport-security" in h,
                "hsts",
                "No Strict-Transport-Security header.",
                "Send Strict-Transport-Security: max-age=31536000; includeSubDomains.",
            )
        )
    return [
        Finding(rule, message, Severity.MODERATE, hint=hint, help_url=_OWASP_HEADERS_URL)
        for present, rule, message, hint in wanted
        if not present
    ]


def check_security(visit: PageVisit, limits: Thresholds) -> CheckResult:
    """Fail on plain HTTP, mixed content and cookies without Secure; warn on headers."""
    findings: list[Finding] = []
    if not visit.is_https and not visit.is_local:
        findings.append(
            Finding(
                "https",
                "The page is served over plain HTTP.",
                Severity.SERIOUS,
                hint="Serve it over HTTPS and redirect HTTP to HTTPS.",
            )
        )
    findings.extend(
        Finding(
            "mixed-content",
            "An HTTPS page loads a resource over HTTP.",
            Severity.SERIOUS,
            where=issue.url,
            hint="Load it over HTTPS.",
        )
        for issue in visit.request_issues
        if issue.kind == "mixed-content"
    )
    if visit.is_https:
        findings.extend(
            Finding(
                "cookie-secure",
                f"Cookie {c.name!r} is not marked Secure.",
                Severity.SERIOUS,
                hint="Set Secure on every cookie served over HTTPS.",
            )
            for c in visit.cookies
            if not c.secure
        )
    findings.extend(
        Finding(
            "cookie-samesite",
            f"Cookie {c.name!r} has SameSite=None.",
            Severity.MINOR,
            hint="Use SameSite=Lax unless the cookie must cross sites.",
        )
        for c in visit.cookies
        if c.same_site.lower() == "none"
    )
    for header in ("x-powered-by", "server"):
        value = visit.headers.get(header, "")
        if any(ch.isdigit() for ch in value):
            findings.append(
                Finding(
                    "version-disclosure",
                    f"The {header} header reveals a version ({value}).",
                    Severity.MINOR,
                    hint=f"Remove the version from {header}.",
                )
            )
    findings.extend(_header_findings(visit))
    return _result(
        "security",
        Category.SECURITY,
        visit,
        findings,
        fail_at=Severity.SERIOUS,
        ok_message="HTTPS, cookies and security headers look right.",
        hint="Headers are a baseline, not a security test; run a DAST scan before release.",
    )


def check_reliability(visit: PageVisit, limits: Thresholds) -> CheckResult:
    """Fail on uncaught errors and 5xx responses; warn on console errors and 4xx."""
    findings: list[Finding] = []
    if visit.status is not None and visit.status >= 400:
        findings.append(
            Finding(
                "document-status",
                f"The page itself returned HTTP {visit.status}.",
                Severity.CRITICAL if visit.status >= 500 else Severity.SERIOUS,
            )
        )
    findings.extend(
        Finding("page-error", message[:500], Severity.SERIOUS, hint="An uncaught exception.")
        for message in visit.page_errors
    )
    for issue in visit.request_issues:
        if issue.kind == "http-error" and issue.status is not None:
            severity = Severity.SERIOUS if issue.status >= 500 else Severity.MODERATE
            findings.append(
                Finding(
                    "http-error",
                    f"A {issue.resource_type} request returned HTTP {issue.status}.",
                    severity,
                    where=issue.url,
                )
            )
        elif issue.kind == "failed":
            findings.append(
                Finding(
                    "request-failed",
                    f"A {issue.resource_type} request failed: {issue.detail or 'network error'}.",
                    Severity.MODERATE,
                    where=issue.url,
                )
            )
    findings.extend(
        Finding("console-error", message[:500], Severity.MODERATE)
        for message in visit.console_errors
    )
    return _result(
        "reliability",
        Category.RELIABILITY,
        visit,
        findings,
        fail_at=Severity.SERIOUS,
        ok_message="No errors in the page, its console or its requests.",
    )


_TRACE_CONTEXT_URL = "https://www.w3.org/TR/trace-context/"


def check_observability(visit: PageVisit, limits: Thresholds) -> CheckResult:
    """Warn when a failure on this page couldn't be found in your logs or traces.

    Looks for a request id on the page's response and its own API calls, and a
    W3C ``traceparent`` on those calls. Never fails: it is advice, not a gate.
    """
    findings: list[Finding] = []
    if visit.status is not None and not visit.request_ids:
        findings.append(
            Finding(
                "no-request-id",
                "The page's response has no request id header.",
                Severity.MODERATE,
                hint=(
                    "Return one, such as traceresponse or X-Request-ID, from your server or "
                    "gateway, so a failure a user reports can be found in your logs."
                ),
            )
        )
    if visit.api_calls and not visit.identified_calls:
        findings.append(
            Finding(
                "api-no-request-id",
                f"None of the page's {visit.api_calls} call(s) to its own API returned a "
                "request id header.",
                Severity.MODERATE,
                hint="Return traceresponse or X-Request-ID from the API too.",
            )
        )
    if visit.api_calls and not visit.traced_calls:
        findings.append(
            Finding(
                "no-trace-context",
                f"None of the page's {visit.api_calls} call(s) to its own API sent a "
                "traceparent header, so a slow call can't be followed from browser to server.",
                Severity.MINOR,
                hint="Add OpenTelemetry's browser fetch instrumentation, or your APM's agent.",
                help_url=_TRACE_CONTEXT_URL,
            )
        )
    result = _result(
        "observability",
        Category.OBSERVABILITY,
        visit,
        findings,
        fail_at=Severity.CRITICAL,
        ok_message=(
            "Requests can be traced: request ids returned, trace context sent."
            if visit.api_calls
            else "The page's response carries a request id."
        ),
        metrics={
            "api_calls": float(visit.api_calls),
            "traced_calls": float(visit.traced_calls),
            "identified_calls": float(visit.identified_calls),
        },
        hint="Make each request findable in your logs and traces.",
    )
    result.gate = False
    if visit.request_ids:
        result.evidence.append(Evidence("note", "request id headers", data=list(visit.request_ids)))
    return result


def check_ai_calls(visit: PageVisit, limits: Thresholds) -> CheckResult:
    """Fail when the page calls a model API straight from the browser.

    A browser can only call one with the API key, so every visitor gets the key
    and can spend on it.
    """
    findings = [
        Finding(
            "ai-key-in-browser",
            f"The page calls {host} from the browser ({count} time(s)).",
            Severity.SERIOUS,
            hint=(
                "The key ships to every visitor, who can spend on it. "
                "Call the model from your server and send the page the answer."
            ),
            where=host,
        )
        for host, count in sorted(visit.ai_calls.items())
    ]
    return _result(
        "ai-cost",
        Category.AI_COST,
        visit,
        findings,
        fail_at=Severity.SERIOUS,
        ok_message="The page calls no model API from the browser.",
        metrics={"ai_calls": float(sum(visit.ai_calls.values()))},
    )


BUILTIN_CHECKS: tuple[CheckFn, ...] = (
    check_performance,
    check_accessibility,
    check_security,
    check_reliability,
    check_observability,
    check_ai_calls,
)


def planned_checks(target: str) -> list[CheckResult]:
    """Say plainly which NFRs are not covered yet, instead of leaving them out."""
    planned = ((Category.VISUAL, "visual"),)
    return [
        CheckResult(
            name,
            category,
            Status.SKIPPED,
            target=target,
            gate=False,
            message="Planned for 2.0 beta.",
        )
        for category, name in planned
    ]


def _plugin_checks() -> list[CheckFn]:
    loaded: list[CheckFn] = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        fn = ep.load()
        if not callable(fn):
            msg = f"Entry point {ep.name!r} in {ENTRY_POINT_GROUP} is not callable."
            raise TypeError(msg)
        loaded.append(fn)
    return loaded


def check_page(
    visit: PageVisit,
    limits: Thresholds | None = None,
    checks: Iterable[CheckFn] | None = None,
) -> list[CheckResult]:
    """Run every check on one visit. A check that crashes is reported as errored."""
    limits = limits or Thresholds()
    selected = list(checks) if checks is not None else [*BUILTIN_CHECKS, *_plugin_checks()]
    results: list[CheckResult] = []
    for fn in selected:
        try:
            results.append(fn(visit, limits))
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
            results.append(
                CheckResult(
                    getattr(fn, "__name__", "check"),
                    Category.RELIABILITY,
                    Status.ERRORED,
                    target=visit.url,
                    message=f"The check crashed: {type(exc).__name__}: {exc}",
                    hint="This is a bug in the check, not in your page. Please report it.",
                )
            )
    return results

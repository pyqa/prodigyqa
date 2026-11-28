from __future__ import annotations

from typing import Any

import pytest

from prodigyqa.nfr import CookieInfo, PageVisit, RequestIssue, Thresholds, check_page
from prodigyqa.nfr.checks import (
    check_accessibility,
    check_performance,
    check_reliability,
    check_security,
    planned_checks,
)
from prodigyqa.nfr.visit import keep_security_headers, redact_url
from prodigyqa.results import Category, CheckResult, Status

GOOD_HEADERS = {
    "content-security-policy": "default-src 'self'; frame-ancestors 'self'",
    "strict-transport-security": "max-age=31536000",
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
}
LIMITS = Thresholds()


def visit(**overrides: Any) -> PageVisit:
    base: dict[str, Any] = {
        "url": "https://example.com/",
        "status": 200,
        "headers": dict(GOOD_HEADERS),
        "timings": {"lcp_ms": 1200.0, "cls": 0.01, "ttfb_ms": 100.0, "load_ms": 900.0},
        "axe": {"violations": [], "passes": [{"id": "image-alt"}]},
        "request_ids": ["traceresponse"],
    }
    base.update(overrides)
    return PageVisit(**base)


def test_a_healthy_page_passes_every_check() -> None:
    results = check_page(visit(), checks=None)
    statuses = {r.name: r.status for r in results}
    assert statuses == {
        "performance": Status.PASSED,
        "accessibility": Status.PASSED,
        "security": Status.PASSED,
        "reliability": Status.PASSED,
        "observability": Status.PASSED,
        "ai-cost": Status.PASSED,
    }
    assert all(r.target == "https://example.com/" for r in results)


def test_slow_lcp_fails_and_says_by_how_much() -> None:
    result = check_performance(visit(timings={"lcp_ms": 4100.0, "cls": 0.0}), LIMITS)
    assert result.status is Status.FAILED
    assert "4100ms, over the 2500ms gate" in result.findings[0].message
    assert result.metrics["lcp_ms"] == 4100.0


def test_layout_shift_fails() -> None:
    result = check_performance(visit(timings={"lcp_ms": 100.0, "cls": 0.3}), LIMITS)
    assert result.status is Status.FAILED
    assert result.findings[0].rule == "cls"


def test_slow_first_byte_only_warns() -> None:
    result = check_performance(
        visit(timings={"lcp_ms": 100.0, "cls": 0.0, "ttfb_ms": 1500.0}), LIMITS
    )
    assert result.status is Status.WARNED
    assert result.hint


def test_thresholds_can_be_relaxed() -> None:
    relaxed = Thresholds.from_mapping({"lcp_ms": 5000})
    assert check_performance(visit(timings={"lcp_ms": 4100.0}), relaxed).status is Status.PASSED


def test_missing_paint_timings_skip_instead_of_passing() -> None:
    result = check_performance(visit(timings={"ttfb_ms": 10.0}), LIMITS)
    assert result.status is Status.SKIPPED
    assert "no paint timings" in result.message


def test_unknown_threshold_names_the_valid_ones() -> None:
    with pytest.raises(ValueError, match="Unknown threshold"):
        Thresholds.from_mapping({"lcp": 1})
    with pytest.raises(ValueError, match="bad"):
        Thresholds.from_mapping({"a11y_fail_impact": "bad"})


def _violation(impact: str | None, nodes: int = 1) -> dict[str, Any]:
    return {
        "id": "image-alt",
        "impact": impact,
        "help": "Images must have alternative text",
        "helpUrl": "https://dequeuniversity.com/rules/axe/4.14/image-alt",
        "nodes": [{"target": [f"img:nth-child({i})"]} for i in range(nodes)],
    }


def test_serious_axe_violation_fails_with_where_and_help() -> None:
    result = check_accessibility(visit(axe={"violations": [_violation("serious", 5)]}), LIMITS)
    assert result.status is Status.FAILED
    finding = result.findings[0]
    assert finding.where.endswith("and 2 more")
    assert finding.help_url.startswith("https://")


def test_minor_axe_violation_warns_and_unknown_impact_is_moderate() -> None:
    result = check_accessibility(
        visit(axe={"violations": [_violation("minor"), _violation(None), _violation("weird")]}),
        LIMITS,
    )
    assert result.status is Status.WARNED
    assert [f.severity.value for f in result.findings] == ["minor", "moderate", "moderate"]


def test_accessibility_skips_without_axe_and_errors_when_axe_broke() -> None:
    skipped = check_accessibility(visit(axe=None), LIMITS)
    assert skipped.status is Status.SKIPPED
    assert "prodigyqa[ui]" in skipped.hint
    errored = check_accessibility(visit(axe=None, axe_error="CSP blocked it"), LIMITS)
    assert errored.status is Status.ERRORED
    assert errored.message == "CSP blocked it"


def test_plain_http_fails_except_on_localhost() -> None:
    remote = check_security(visit(url="http://example.com/", headers={}), LIMITS)
    assert remote.status is Status.FAILED
    assert remote.findings[0].rule == "https"
    local = check_security(visit(url="http://127.0.0.1:8000/", headers=GOOD_HEADERS), LIMITS)
    assert local.status is Status.PASSED


def test_missing_headers_warn_with_owasp_hints() -> None:
    result = check_security(visit(headers={}), LIMITS)
    assert result.status is Status.WARNED
    rules = {f.rule for f in result.findings}
    assert rules == {"csp", "nosniff", "framing", "referrer-policy", "hsts"}
    assert all("owasp.org" in f.help_url for f in result.findings)


def test_insecure_cookie_and_mixed_content_fail() -> None:
    result = check_security(
        visit(
            cookies=[CookieInfo("session", secure=False, http_only=True, same_site="None")],
            request_issues=[RequestIssue("http://cdn.example.com/a.js", "mixed-content", "script")],
            headers={**GOOD_HEADERS, "x-powered-by": "Express 4.18"},
        ),
        LIMITS,
    )
    assert result.status is Status.FAILED
    rules = [f.rule for f in result.findings]
    assert {"cookie-secure", "cookie-samesite", "mixed-content", "version-disclosure"} <= set(rules)


def test_reliability_failures_and_warnings() -> None:
    broken = check_reliability(
        visit(
            status=503,
            page_errors=["TypeError: x is undefined"],
            request_issues=[RequestIssue("https://example.com/api", "http-error", "fetch", 500)],
        ),
        LIMITS,
    )
    assert broken.status is Status.FAILED
    noisy = check_reliability(
        visit(
            console_errors=["favicon missing"],
            request_issues=[
                RequestIssue("https://example.com/f.ico", "http-error", "image", 404),
                RequestIssue("https://example.com/t", "failed", "fetch", detail="net::ERR_FAILED"),
            ],
        ),
        LIMITS,
    )
    assert noisy.status is Status.WARNED
    assert len(noisy.findings) == 3
    not_found = check_reliability(visit(status=404), LIMITS)
    assert not_found.status is Status.FAILED


def test_a_crashing_check_is_reported_not_raised() -> None:
    def broken(_visit: PageVisit, _limits: Thresholds) -> CheckResult:
        raise KeyError("boom")

    [result] = check_page(visit(), checks=[broken])
    assert result.status is Status.ERRORED
    assert "KeyError" in result.message
    assert result.name == "broken"


def test_planned_checks_are_named_not_hidden() -> None:
    results = planned_checks("site")
    assert {r.category for r in results} == {Category.VISUAL}
    assert all(r.status is Status.SKIPPED and not r.gate for r in results)


def test_check_page_loads_entry_point_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    def extra(v: PageVisit, _limits: Thresholds) -> CheckResult:
        return CheckResult("extra", Category.OBSERVABILITY, Status.PASSED, target=v.url)

    class EP:
        name = "extra"

        def __init__(self, fn: Any) -> None:
            self.fn = fn

        def load(self) -> Any:
            return self.fn

    monkeypatch.setattr(
        "prodigyqa.nfr.checks.entry_points", lambda group: [EP(extra)] if group else []
    )
    assert "extra" in {r.name for r in check_page(visit())}
    monkeypatch.setattr("prodigyqa.nfr.checks.entry_points", lambda group: [EP(42)])
    with pytest.raises(TypeError, match="not callable"):
        check_page(visit())


def test_redaction_drops_queries_and_secret_headers() -> None:
    assert redact_url("https://a.com/p?token=x#frag") == "https://a.com/p"
    kept = keep_security_headers({"Set-Cookie": "s=1", "Authorization": "x", "Server": "nginx"})
    assert kept == {"server": "nginx"}


def test_visit_serialises() -> None:
    data = visit(cookies=[CookieInfo("a", True, True)]).to_dict()
    assert data["cookies"][0] == {
        "name": "a",
        "secure": True,
        "http_only": True,
        "same_site": "Lax",
    }

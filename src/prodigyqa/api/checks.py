"""Turn a Schemathesis run into prodigyqa checks. Pure functions of its reports.

Schemathesis writes a JSON run report (the verdict, failure codes, errors and
warnings) and a JUnit file (every failure with its details and a ``curl`` line
to reproduce it). :func:`api_checks` reads both and groups the failures into
four checks, one per quality attribute:

=====================  ===============  =========================================
Check                  Category         Schemathesis codes
=====================  ===============  =========================================
``api-server-errors``  reliability      ST101, ST102: 5xx for a request it should
                                        have handled
``api-auth``           security         ST401, ST402: missing credentials or
                                        another user's object accepted
``api-latency``        performance      ST112: slower than ``api_response_ms``
                                        (warns only)
``api-conformance``    functional       everything else: responses that break the
                                        spec, bad input accepted, good input
                                        rejected
=====================  ===============  =========================================

A finding of ``serious`` or worse fails its check; anything less warns.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

from prodigyqa.results import Category, CheckResult, Evidence, Finding, Severity, Status

SERVER_ERRORS = "api-server-errors"
AUTH = "api-auth"
LATENCY = "api-latency"
CONFORMANCE = "api-conformance"
FUZZ = "api-fuzz"

_GROUPS: dict[str, tuple[Category, frozenset[str]]] = {
    SERVER_ERRORS: (Category.RELIABILITY, frozenset({"ST101", "ST102"})),
    AUTH: (Category.SECURITY, frozenset({"ST401", "ST402"})),
    LATENCY: (Category.PERFORMANCE, frozenset({"ST112"})),
}
_SEVERITY = {
    "critical": Severity.CRITICAL,
    "high": Severity.SERIOUS,
    "medium": Severity.MODERATE,
    "low": Severity.MINOR,
}
_PASSED = {
    SERVER_ERRORS: "No 5xx responses.",
    AUTH: "Requests without valid credentials were refused.",
    LATENCY: "Every response arrived within the budget.",
    CONFORMANCE: "Every response matched the spec, and bad input was rejected.",
}
_HINTS = {
    SERVER_ERRORS: "Each finding has a curl line that reproduces the 5xx; start with the first.",
    AUTH: "Make the operation refuse requests without valid credentials (401 or 403).",
    LATENCY: "Profile the slowest operation, or raise api_response_ms if the budget is wrong.",
    CONFORMANCE: (
        "Fix the API or the spec, whichever is wrong. Run `st explain CODE` for what a code means."
    ),
}
_MAX_FINDINGS = 50
_CASE = re.compile(r"^\d+\. Test Case ID: (\S+)", re.MULTILINE)
_BULLET = re.compile(r"^- (ST\d{3}) (.+)$")


@dataclass(frozen=True)
class Failure:
    """One failure Schemathesis found, with what it takes to reproduce it."""

    code: str
    title: str
    operation: str
    detail: str = ""
    reproduce: str = ""
    case_id: str = ""


def group_of(code: str) -> str:
    """Which prodigyqa check a Schemathesis failure code belongs to."""
    for name, (_, codes) in _GROUPS.items():
        if code in codes:
            return name
    return CONFORMANCE


def _case_failures(operation: str, case_id: str, text: str) -> list[Failure]:
    lines = text.splitlines()
    reproduce = ""
    if "Reproduce with:" in lines:
        after = lines[lines.index("Reproduce with:") + 1 :]
        reproduce = next((line.strip() for line in after if line.strip()), "")
    found: list[Failure] = []
    for i, line in enumerate(lines):
        match = _BULLET.match(line)
        if not match:
            continue
        block: list[str] = []
        for following in lines[i + 1 :]:
            if _BULLET.match(following) or following.startswith(("[", "Reproduce with:")):
                break
            if following.strip():
                block.append(following.strip())
        # A server error may carry the server's traceback; its last line names the exception.
        traceback = any(b.startswith("Traceback") for b in block)
        detail = (block[-1] if traceback else block[0]) if block else ""
        found.append(Failure(match[1], match[2].strip(), operation, detail, reproduce, case_id))
    return found


def parse_junit(text: str) -> tuple[list[Failure], list[str]]:
    """Read Schemathesis's JUnit file: every failure, and the messages of errors.

    Returns:
        The failures, and one message per error (such as a schema that won't load).
    """
    root = ET.fromstring(text)  # noqa: S314 - our own subprocess wrote it
    failures: list[Failure] = []
    errors: list[str] = []
    for case in root.iter("testcase"):
        operation = case.get("name", "")
        for element in case:
            body = element.text or ""
            if element.tag == "error":
                # The title, then the line that says what went wrong.
                lines = [line.strip() for line in body.splitlines() if line.strip()][:2]
                errors.append(": ".join([operation, *lines]))
            elif element.tag == "failure":
                starts = [m.start() for m in _CASE.finditer(body)] or [0]
                for start, end in zip(starts, [*starts[1:], len(body)], strict=True):
                    chunk = body[start:end]
                    case_id = m[1] if (m := _CASE.match(chunk)) else ""
                    failures.extend(_case_failures(operation, case_id, chunk))
    return failures, errors


def _from_summary(report: dict[str, Any]) -> list[Failure]:
    """Failures from the JSON summary alone, when the JUnit file is missing."""
    return [
        Failure(str(item.get("code", "")), str(item.get("title", item.get("code", ""))), str(op))
        for item in report.get("failures") or []
        for op in item.get("operations") or [""]
    ]


def _status(findings: list[Finding], gate: bool) -> Status:
    if not findings:
        return Status.PASSED
    worst = max(f.severity.rank for f in findings)
    return Status.FAILED if gate and worst >= Severity.SERIOUS.rank else Status.WARNED


def api_checks(
    target: str,
    report: dict[str, Any] | None,
    junit: str | None = None,
    *,
    ignore: tuple[str, ...] = (),
    output: str = "",
) -> list[CheckResult]:
    """The four API checks for one spec, from Schemathesis's JSON report and JUnit file.

    Args:
        target: The spec or API, as the report should name it.
        report: The parsed JSON run report, or ``None`` when there is none.
        junit: The JUnit file's text, for each failure's details and curl line.
        ignore: Failure codes to leave out.
        output: What the run printed, shown when it could not test anything.
    """
    failures: list[Failure] = []
    errors: list[str] = []
    if junit:
        try:
            failures, errors = parse_junit(junit)
        except ET.ParseError:
            failures = []
    if report and not failures:
        failures = _from_summary(report)
    if report is None or (report.get("operations") is None and report.get("exit_code") == 2):
        why = "; ".join(errors) or (output.strip().splitlines() or ["no report was written"])[-1]
        return [
            CheckResult(
                FUZZ,
                Category.RELIABILITY,
                Status.ERRORED,
                target=target,
                message=f"Could not fuzz the API: {why}",
                hint="Check that the spec URL or path is right and the API is up.",
                evidence=[Evidence("log", "schemathesis output", data=output[-4000:])]
                if output
                else [],
            )
        ]

    if (report.get("operations") or {}).get("tested") == 0:
        return [
            CheckResult(
                FUZZ,
                Category.RELIABILITY,
                Status.ERRORED,
                target=target,
                message="No operations were tested, so nothing was checked.",
                hint=(
                    "Only GET, HEAD and OPTIONS are sent by default. If the API has none, "
                    'allow more with methods = ["*"] in [tool.prodigyqa.api], against a test '
                    "environment."
                ),
            )
        ]

    severity = {
        str(f.get("code")): _SEVERITY.get(str(f.get("severity")), Severity.MODERATE)
        for f in report.get("failures") or []
    }
    by_group: dict[str, list[Finding]] = {name: [] for name in (*_GROUPS, CONFORMANCE)}
    seen: set[tuple[str, str, str]] = set()
    for failure in failures:
        key = (failure.code, failure.operation, failure.detail)
        if failure.code in ignore or key in seen:
            continue
        seen.add(key)
        by_group[group_of(failure.code)].append(
            Finding(
                rule=failure.code,
                message=f"{failure.title}: {failure.detail}" if failure.detail else failure.title,
                severity=severity.get(failure.code, Severity.MODERATE),
                where=failure.operation,
                hint=f"Reproduce with: {failure.reproduce}" if failure.reproduce else "",
                help_url="https://schemathesis.readthedocs.io/en/stable/reference/checks/",
            )
        )

    operations = report.get("operations") or {}
    cases = report.get("test_cases") or {}
    metrics = {
        "operations": float(operations.get("tested", 0)),
        "cases": float(cases.get("generated", 0)),
    }
    warnings = {k: v for k, v in (report.get("warnings") or {}).items() if v}
    results: list[CheckResult] = []
    if errors:
        results.append(
            CheckResult(
                FUZZ,
                Category.RELIABILITY,
                Status.WARNED,
                target=target,
                message=f"{len(errors)} part(s) could not be fully tested: {'; '.join(errors)}",
                hint="The rest of the API was tested. See the schemathesis output for the cause.",
                gate=False,
                evidence=[Evidence("log", "schemathesis output", data=output[-4000:])]
                if output
                else [],
            )
        )
    for name, findings in by_group.items():
        category = _GROUPS[name][0] if name in _GROUPS else Category.FUNCTIONAL
        gate = name != LATENCY
        status = _status(findings, gate)
        hint = _HINTS[name] if findings else ""
        if name == AUTH and "missing_auth" in warnings:
            hint = (
                "Some operations answered 401 or 403, so they were barely tested. "
                'Add credentials in [tool.prodigyqa.api] headers, like Authorization = "Bearer '
                '${API_TOKEN}".'
            )
            status = Status.WARNED if status is Status.PASSED else status
        shown = sorted(findings, key=lambda f: -f.severity.rank)
        results.append(
            CheckResult(
                name,
                category,
                status,
                target=target,
                message=(
                    f"{len(findings)} problem(s) in {int(metrics['cases'])} generated requests."
                    if findings
                    else _PASSED[name]
                ),
                hint=hint,
                gate=gate,
                metrics=dict(metrics),
                findings=shown[:_MAX_FINDINGS],
            )
        )
    return results

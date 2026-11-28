"""What every code check shares: how findings become a status."""

from __future__ import annotations

from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

MAX_FINDINGS = 100


def verdict(findings: list[Finding], gate: bool = True) -> Status:
    """Fail at ``serious`` or worse when the check gates; otherwise warn."""
    if not findings:
        return Status.PASSED
    worst = max(f.severity.rank for f in findings)
    return Status.FAILED if gate and worst >= Severity.SERIOUS.rank else Status.WARNED


def result(
    name: str,
    category: Category,
    findings: list[Finding],
    *,
    target: str,
    passed: str,
    problem: str,
    hint: str,
    files: int,
    gate: bool = True,
) -> CheckResult:
    """One check from its findings, worst first."""
    shown = sorted(findings, key=lambda f: (-f.severity.rank, f.where))
    status = verdict(findings, gate)
    return CheckResult(
        name,
        category,
        status,
        target=target,
        message=f"{len(findings)} {problem} in {files} file(s) checked." if findings else passed,
        hint=hint if findings else "",
        gate=gate,
        metrics={"files": float(files), "findings": float(len(findings))},
        findings=shown[:MAX_FINDINGS],
    )

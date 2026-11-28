"""Render a run as JUnit XML, the format every CI system can summarise."""

from __future__ import annotations

from collections import defaultdict
from xml.etree import ElementTree as ET

from prodigyqa.results import CheckResult, Run, Status


def _detail(check: CheckResult) -> str:
    lines = [check.message] if check.message else []
    if check.hint:
        lines.append(f"Fix: {check.hint}")
    lines.extend(
        f"[{f.severity}] {f.rule}: {f.message}" + (f" ({f.where})" if f.where else "")
        for f in check.findings
    )
    return "\n".join(lines)


def render_junit(run: Run) -> str:
    """Return JUnit XML with one test suite per category.

    JUnit has no "warning" outcome, so warned checks are reported as passing
    test cases with their details in ``system-out``. The HTML report and
    ``results.json`` keep the distinction.
    """
    by_category: dict[str, list[CheckResult]] = defaultdict(list)
    for check in run.sorted_checks():
        by_category[check.category.value].append(check)

    root = ET.Element("testsuites", name="prodigyqa", tests=str(len(run.checks)))
    for category, checks in sorted(by_category.items()):
        suite = ET.SubElement(
            root,
            "testsuite",
            name=category,
            tests=str(len(checks)),
            failures=str(sum(c.status is Status.FAILED for c in checks)),
            errors=str(sum(c.status is Status.ERRORED for c in checks)),
            skipped=str(sum(c.status is Status.SKIPPED for c in checks)),
            time=f"{sum(c.duration_s for c in checks):.3f}",
        )
        for check in checks:
            name = f"{check.name} [{check.target}]" if check.target else check.name
            case = ET.SubElement(
                suite, "testcase", classname=category, name=name, time=f"{check.duration_s:.3f}"
            )
            detail = _detail(check)
            if check.status is Status.FAILED:
                ET.SubElement(case, "failure", message=check.message or "failed").text = detail
            elif check.status is Status.ERRORED:
                ET.SubElement(case, "error", message=check.message or "errored").text = detail
            elif check.status is Status.SKIPPED:
                ET.SubElement(case, "skipped", message=check.message or "skipped")
            elif check.status is Status.WARNED:
                ET.SubElement(case, "system-out").text = f"WARNING\n{detail}"
    ET.indent(root)
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"

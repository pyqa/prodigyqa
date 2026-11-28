"""Attach evidence and record your own checks. No browser needed.

Run: uv run pytest examples/reporting --qa-report=prodigyqa-report
"""

from prodigyqa.plugin import QA
from prodigyqa.results import Category, CheckResult, Status


def test_order_total(qa: QA) -> None:
    order = {"items": 3, "total": 29.97}
    qa.attach("order", data=order)  # shown under the test in report.html
    assert order["total"] == 29.97


def test_api_latency_budget(qa: QA) -> None:
    latency_ms = 180.0  # measured by your own code
    qa.record(
        CheckResult(
            "checkout API latency",
            Category.PERFORMANCE,
            Status.PASSED if latency_ms <= 300 else Status.FAILED,
            metrics={"p95_ms": latency_ms},
            hint="Budget is 300 ms at p95.",
        )
    )

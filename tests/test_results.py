import json
from pathlib import Path

import pytest

from prodigyqa.results import (
    SCHEMA_VERSION,
    Category,
    CheckResult,
    Evidence,
    Finding,
    Run,
    Severity,
    Status,
)


def check(status: Status, name: str = "c", category: Category = Category.FUNCTIONAL) -> CheckResult:
    return CheckResult(name=name, category=category, status=status)


def test_empty_run_passes() -> None:
    run = Run()
    assert run.verdict is Status.PASSED
    assert run.exit_code == 0


@pytest.mark.parametrize(
    ("statuses", "verdict"),
    [
        ([Status.PASSED, Status.SKIPPED], Status.PASSED),
        ([Status.PASSED, Status.WARNED], Status.WARNED),
        ([Status.WARNED, Status.FAILED], Status.FAILED),
        ([Status.PASSED, Status.ERRORED], Status.FAILED),
    ],
)
def test_verdict_is_derived_from_checks(statuses: list[Status], verdict: Status) -> None:
    run = Run(checks=[check(s) for s in statuses])
    assert run.verdict is verdict


def test_release_profile_turns_warnings_into_failures() -> None:
    run = Run(profile="release", checks=[check(Status.WARNED)])
    assert run.verdict is Status.FAILED
    assert run.exit_code == 1


def test_sorted_checks_put_what_needs_action_first() -> None:
    run = Run(
        checks=[check(Status.PASSED, "a"), check(Status.SKIPPED, "b"), check(Status.FAILED, "c")]
    )
    assert [c.status for c in run.sorted_checks()] == [
        Status.FAILED,
        Status.PASSED,
        Status.SKIPPED,
    ]


def test_summary_lists_every_status() -> None:
    run = Run(checks=[check(Status.FAILED), check(Status.FAILED)])
    assert run.summary["failed"] == 2
    assert set(run.summary) == {s.value for s in Status}


def test_round_trip_through_json() -> None:
    original = Run(
        target="https://example.com",
        checks=[
            CheckResult(
                name="accessibility",
                category=Category.ACCESSIBILITY,
                status=Status.FAILED,
                message="2 serious violations",
                metrics={"violations": 2.0},
                findings=[Finding("color-contrast", "Low contrast", Severity.SERIOUS)],
                evidence=[Evidence("axe", "axe results", data={"violations": 2})],
            )
        ],
    )
    data = json.loads(original.to_json())
    assert data["schema_version"] == SCHEMA_VERSION
    assert data["verdict"] == "failed"
    restored = Run.from_dict(data)
    assert restored.checks == original.checks
    assert restored.verdict is Status.FAILED


def test_newer_schema_is_refused_with_a_clear_message() -> None:
    with pytest.raises(ValueError, match="Upgrade prodigyqa"):
        Run.from_dict({"schema_version": "999"})


def test_load_reads_a_results_file(tmp_path: Path) -> None:
    path = tmp_path / "results.json"
    path.write_text(Run(target="t").to_json(), encoding="utf-8")
    assert Run.load(path).target == "t"


def test_needs_action() -> None:
    assert check(Status.WARNED).needs_action
    assert not check(Status.SKIPPED).needs_action


def test_severity_rank() -> None:
    assert Severity.CRITICAL.rank > Severity.SERIOUS.rank > Severity.INFO.rank

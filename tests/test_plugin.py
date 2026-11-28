import json
from typing import Any

import pytest

SUITE = """
import pytest

def test_passes():
    assert True

def test_fails():
    assert 1 == 2, "numbers differ"

@pytest.fixture
def broken():
    raise RuntimeError("setup blew up")

def test_errors_in_setup(broken):
    pass

def test_skips():
    pytest.skip("not on this OS")

@pytest.mark.xfail(reason="known bug")
def test_xfails():
    assert False

def test_attaches(qa):
    qa.attach("order", data={"id": 42})
"""


def read_results(pytester: pytest.Pytester) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((pytester.path / "out" / "results.json").read_text("utf-8"))
    return data


def test_every_outcome_becomes_a_check(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(SUITE)
    result = pytester.runpytest("--qa-report=out")
    result.assert_outcomes(passed=2, failed=1, errors=1, skipped=1, xfailed=1)
    data = read_results(pytester)
    statuses = {c["name"].split("::")[-1]: c["status"] for c in data["checks"]}
    assert statuses == {
        "test_passes": "passed",
        "test_fails": "failed",
        "test_errors_in_setup": "errored",
        "test_skips": "skipped",
        "test_xfails": "skipped",
        "test_attaches": "passed",
    }
    assert data["verdict"] == "failed"
    messages = {c["name"].split("::")[-1]: c["message"] for c in data["checks"]}
    assert "numbers differ" in messages["test_fails"]
    assert "setup blew up" in messages["test_errors_in_setup"]
    assert messages["test_skips"] == "not on this OS"
    assert messages["test_xfails"] == "expected failure: known bug"
    attached = next(c for c in data["checks"] if c["name"].endswith("test_attaches"))
    assert attached["evidence"] == [
        {"kind": "note", "name": "order", "data": {"id": 42}, "path": None}
    ]
    result.stdout.fnmatch_lines(["*prodigyqa: failed*report:*report.html*"])


def test_no_report_unless_asked(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_ok(): pass")
    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
    assert not (pytester.path / "prodigyqa-report").exists()
    result.stdout.fnmatch_lines(["*prodigyqa: passed*--qa-report*"])


def test_report_dir_from_ini(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nqa_report = out\n")
    pytester.makepyfile("def test_ok(): pass")
    pytester.runpytest().assert_outcomes(passed=1)
    assert read_results(pytester)["verdict"] == "passed"


def test_recorded_check_can_fail_a_passing_session(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        from prodigyqa.results import CheckResult, Category, Status

        def test_page(qa):
            qa.record(CheckResult("accessibility", Category.ACCESSIBILITY, Status.FAILED,
                                  message="1 critical violation"))
        """
    )
    result = pytester.runpytest("--qa-report=out")
    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    data = read_results(pytester)
    assert data["checks"][0]["category"] == "accessibility"


def test_release_profile_fails_on_warnings(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        from prodigyqa.results import CheckResult, Category, Status

        def test_page(qa):
            qa.record(CheckResult("security", Category.SECURITY, Status.WARNED, gate=False))
        """
    )
    assert pytester.runpytest().ret == pytest.ExitCode.OK
    assert pytester.runpytest("--qa-profile=release").ret == pytest.ExitCode.TESTS_FAILED


def test_bad_profile_in_ini_is_a_usage_error(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nqa_profile = strict\n")
    pytester.makepyfile("def test_ok(): pass")
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR


def test_parallel_run_gives_one_report(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(SUITE)
    result = pytester.runpytest_subprocess("-n", "2", "--qa-report=out")
    result.assert_outcomes(passed=2, failed=1, errors=1, skipped=1, xfailed=1)
    data = read_results(pytester)
    assert len(data["checks"]) == 6
    attached = next(c for c in data["checks"] if c["name"].endswith("test_attaches"))
    assert attached["evidence"][0]["data"] == {"id": 42}

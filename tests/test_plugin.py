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


NFR_SUITE = """
from prodigyqa.results import Category, CheckResult, Status

def _page_check(request, status):
    result = CheckResult("accessibility", Category.ACCESSIBILITY, status, target="https://a/")
    request.node.user_properties.append(
        ("prodigyqa", {"type": "nfr", "result": result.to_dict()})
    )

def test_first_visit(request):
    _page_check(request, Status.PASSED)

def test_second_visit(request):
    _page_check(request, Status.FAILED)
"""


def test_page_checks_keep_the_worst_result_per_page(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(NFR_SUITE)
    result = pytester.runpytest("--qa-report=out")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    data = read_results(pytester)
    pages = [c for c in data["checks"] if c["name"] == "accessibility"]
    assert len(pages) == 1
    assert pages[0]["status"] == "failed"
    visited = pages[0]["evidence"][-1]
    assert visited["name"] == "visited by"
    assert visited["data"] == [
        "test_page_checks_keep_the_worst_result_per_page.py::test_first_visit",
        "test_page_checks_keep_the_worst_result_per_page.py::test_second_visit",
    ]
    assert {c["name"] for c in data["checks"]} >= {"observability", "visual", "ai-cost"}


def test_qa_nfr_flag_and_ini(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_ok(): pass")
    pytester.runpytest("--qa-nfr", "--qa-report=out").assert_outcomes(passed=1)
    assert any(c["name"] == "visual" for c in read_results(pytester)["checks"])
    pytester.makeini("[pytest]\nqa_nfr = true\nqa_report = out2\n")
    pytester.runpytest().assert_outcomes(passed=1)
    data = json.loads((pytester.path / "out2" / "results.json").read_text("utf-8"))
    assert any(c["name"] == "visual" for c in data["checks"])


def test_bad_project_config_is_a_usage_error(pytester: pytest.Pytester) -> None:
    pytester.makefile(".toml", prodigyqa="profile = 'strict'\n")
    pytester.makepyfile("def test_ok(): pass")
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*profile must be*"])


def test_locator_files_load_at_start_and_flag_same_element(pytester: pytest.Pytester) -> None:
    pytester.makefile(".toml", prodigyqa='locators = ["ui.toml"]\n')
    pytester.makefile(
        ".toml", ui='[login]\na = { value = "email" }\nb = { by = "ID", value = "email" }\n'
    )
    pytester.makepyfile("def test_ok(): pass")
    result = pytester.runpytest()
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*locators login.a, login.b find the same element*"])


def test_a_broken_locator_file_stops_the_run_with_the_reason(pytester: pytest.Pytester) -> None:
    pytester.makefile(".toml", prodigyqa='locators = "ui.toml"\n')
    pytester.makefile(".toml", ui='a = { label = "A", css = "#a" }\n')
    pytester.makepyfile("def test_ok(): pass")
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*ui.toml: a: Give exactly one way*"])


def test_an_import_error_is_recorded_as_an_errored_check(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_broken="import not_a_real_module\n")
    pytester.runpytest("--qa-report=out")
    data = read_results(pytester)
    assert data["verdict"] == "failed"
    [check] = data["checks"]
    assert check["name"] == "test_broken.py"
    assert check["status"] == "errored"
    assert "not_a_real_module" in check["message"]


def test_summary_line_is_plain_ascii(pytester: pytest.Pytester) -> None:
    """Windows consoles and CI logs decode it with whatever code page they have."""
    pytester.makepyfile("def test_ok():\n    pass\n")
    result = pytester.runpytest()
    [line] = [line for line in result.outlines if "prodigyqa:" in line]
    assert line.isascii()

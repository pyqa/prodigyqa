"""prodigyqa as an MCP server: the four tools, their guards, and the five gates on itself."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from prodigyqa import cli
from prodigyqa.executor import Job, Outcome
from prodigyqa.mcp import MCPSession, probe
from prodigyqa.mcp.checks import check_conformance, check_tool_poisoning
from prodigyqa.mcp.server import Project, _clip, build_server
from prodigyqa.report import write_report
from prodigyqa.results import Category, CheckResult, Run, Status

CART = """
import pytest

def test_total():
    assert 1 + 2 == 3

@pytest.mark.slow
def test_empty():
    assert sum([]) == 1

def test_tax():
    assert round(10 * 1.2) == 13

def test_discount():
    assert 10 - 1 == 8
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.prodigyqa]\nreport = "qa"\n\n[tool.pytest.ini_options]\nmarkers = ["slow"]\n',
        encoding="utf-8",
    )
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_cart.py").write_text(CART, encoding="utf-8")
    return tmp_path


@pytest.fixture
def server(root: Path) -> Any:
    with MCPSession(build_server(Project(root))) as session:
        yield session


def structured(call: Any) -> dict[str, Any]:
    assert call.ok, call.text
    assert isinstance(call.structured, dict)
    return call.structured


def test_run_tests_gives_a_short_verdict_and_what_failed(server: Any, root: Path) -> None:
    summary = structured(server.call("run_tests"))
    assert summary["verdict"] == "failed"
    assert summary["counts"] == {"failed": 3, "passed": 1}
    assert {f["name"] for f in summary["failures"]} == {
        "tests/test_cart.py::test_empty",
        "tests/test_cart.py::test_tax",
        "tests/test_cart.py::test_discount",
    }
    assert summary["failures"][0]["file"] == "tests/test_cart.py"
    assert summary["more"] == 0
    assert summary["report"] == str((root / "qa" / "report.html").resolve())
    assert "get_failure" in summary["next_step"]
    assert (root / "qa" / "results.json").is_file()


def test_get_failure_shows_the_traceback_and_how_to_rerun(server: Any) -> None:
    server.call("run_tests")
    detail = structured(server.call("get_failure", name="tests/test_cart.py::test_tax"))
    assert detail["status"] == "failed"
    assert detail["message"] == "assert 12 == 13"
    assert "test_cart.py" in detail["evidence"][0]["text"]
    assert detail["rerun"] == "run_tests with paths=['tests/test_cart.py::test_tax']"

    missing = server.call("get_failure", name="tax")
    assert not missing.ok
    assert "Did you mean: tests/test_cart.py::test_tax?" in missing.text


def test_list_failures_pages_through_the_latest_run(server: Any) -> None:
    server.call("run_tests")
    first = structured(server.call("list_failures", limit=2))
    assert first["total"] == 3
    assert len(first["failures"]) == 2
    assert first["next_offset"] == 2
    rest = structured(server.call("list_failures", offset=2, limit=2))
    assert len(rest["failures"]) == 1
    assert rest["next_offset"] is None


def test_paths_keywords_markers_and_last_failed_narrow_the_run(server: Any) -> None:
    by_node = structured(server.call("run_tests", paths=["tests/test_cart.py::test_total"]))
    assert by_node["counts"] == {"passed": 1}
    assert by_node["next_step"] == "Nothing needs attention."
    by_keyword = structured(server.call("run_tests", paths=["tests"], keyword="tax"))
    assert by_keyword["counts"] == {"failed": 1}
    by_marker = structured(server.call("run_tests", marker="slow"))
    assert by_marker["counts"] == {"failed": 1}
    structured(server.call("run_tests"))
    last = structured(server.call("run_tests", last_failed=True))
    assert last["counts"] == {"failed": 3}
    none = structured(server.call("run_tests", keyword="nothing_matches_this"))
    assert none["verdict"] == "passed"
    assert none["next_step"].startswith("No tests or checks ran")


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("../elsewhere", "is outside the project"),
        ("-p", "is not a test path"),
        ("--rootdir=/", "is not a test path"),
        ("tests/test_missing.py", "does not exist"),
        ("", "is not a test path"),
    ],
)
def test_test_paths_must_be_inside_the_project(server: Any, path: str, message: str) -> None:
    call = server.call("run_tests", paths=[path])
    assert not call.ok
    assert message in call.text


def test_check_runs_prodigyqa_check_with_tests(server: Any) -> None:
    summary = structured(server.call("check", tests=["tests/test_cart.py::test_total"]))
    assert summary["counts"]["passed"] >= 1
    assert all(f["category"] != "functional" for f in summary["failures"])


def test_check_refuses_what_it_cannot_check(server: Any) -> None:
    call = server.call("check", urls=["file:///etc/passwd"])
    assert not call.ok
    assert "must start with http:// or https://" in call.text


def test_check_with_nothing_set_up_checks_the_project_files(server: Any) -> None:
    summary = structured(server.call("check"))
    assert summary["counts"]["passed"] >= 1
    assert summary["verdict"] != "failed"


def test_the_latest_run_can_be_one_a_person_left(root: Path) -> None:
    project = Project(root)
    with MCPSession(build_server(project)) as server:
        before = server.call("list_failures")
        assert not before.ok
        assert "There is no run yet" in before.text
        run = Run()
        run.add(CheckResult("lcp", Category.PERFORMANCE, Status.WARNED, message="3.1 s"))
        write_report(run, root / "qa")
        page = structured(server.call("list_failures"))
        assert page["failures"] == [
            {
                "name": "lcp",
                "status": "warned",
                "category": "performance",
                "message": "3.1 s",
                "file": "",
            }
        ]
        detail = structured(server.call("get_failure", name="lcp"))
        assert detail["rerun"] == "check, with the same urls"
        (root / "qa" / "results.json").unlink()
        project.latest = run
        assert structured(server.call("list_failures"))["total"] == 1


class Canned:
    """An executor that returns a fixed outcome without running anything."""

    name = "canned"

    def __init__(self, outcome: Outcome) -> None:
        self.outcome = outcome

    def start(self, job: Job) -> None:
        pass

    def run(self) -> int | None:
        return self.outcome.exit_code

    def collect(self) -> Outcome:
        return self.outcome

    def stop(self) -> None:
        pass


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (Outcome(run=None, exit_code=None, output="still going", timed_out=True), "was stopped"),
        (Outcome(run=None, exit_code=4, output="usage: pytest"), "wrote no results (exit code 4)"),
    ],
)
def test_runs_that_produce_no_results_say_why(root: Path, outcome: Outcome, message: str) -> None:
    project = Project(root, executor=lambda: Canned(outcome))
    with MCPSession(build_server(project)) as server:
        call = server.call("run_tests")
    assert not call.ok
    assert message in call.text
    assert outcome.output in call.text


def test_long_text_keeps_its_end() -> None:
    assert _clip("short") == "short"
    clipped = _clip("x" * 10_000 + "the error")
    assert clipped.startswith("[first 4009 characters cut]")
    assert clipped.endswith("the error")


def test_prodigyqa_passes_its_own_mcp_gates(root: Path) -> None:
    snap = probe(build_server(Project(root)))
    assert {t.name for t in snap.tools} == {"run_tests", "check", "list_failures", "get_failure"}
    assert check_conformance(snap).status is Status.PASSED
    assert check_tool_poisoning(snap).status is Status.PASSED
    read_only = {t.name for t in snap.tools if t.annotations.get("read_only_hint")}
    assert read_only == {"list_failures", "get_failure"}


def test_prodigyqa_mcp_serves_over_stdio(root: Path) -> None:
    command = f'"{sys.executable}" -m prodigyqa.cli mcp --project "{root}"'
    if sys.platform != "win32":
        command = f"{sys.executable} -m prodigyqa.cli mcp --project {root}"
    with MCPSession(command) as server:
        assert server.server_name == "prodigyqa"
        assert "run_tests" in server.instructions
        summary = structured(server.call("run_tests", paths=["tests/test_cart.py::test_total"]))
    assert summary["verdict"] == "passed"


def test_the_mcp_command_starts_the_server(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    started: list[Path | None] = []
    monkeypatch.setattr("prodigyqa.mcp.server.serve", started.append)
    assert cli.main(["mcp", "--project", str(root)]) == cli.EXIT_OK
    assert started == [root]

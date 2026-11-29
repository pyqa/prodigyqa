"""The executor contract and the local executor, on real pytest processes."""

from __future__ import annotations

import sys
import time
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Any

import pytest

from prodigyqa import executor as executor_module
from prodigyqa.container import DockerExecutor
from prodigyqa.executor import (
    ENTRY_POINT_GROUP,
    Executor,
    ExecutorError,
    Job,
    LocalExecutor,
    Outcome,
    command_for,
    execute,
    executor_names,
    get_executor,
)
from prodigyqa.results import Run, Status


def project(tmp_path: Path, source: str) -> Path:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_cart.py").write_text(source, encoding="utf-8")
    return tmp_path


CART = """
def test_total():
    assert 1 + 2 == 3

def test_empty():
    assert sum([]) == 1
"""


def test_a_local_run_returns_the_results_and_the_report(tmp_path: Path) -> None:
    root = project(tmp_path, CART)
    outcome = execute(LocalExecutor(), Job("tests", ("tests",), root, root / "out"))
    assert outcome.exit_code == 1
    assert not outcome.timed_out
    assert outcome.run is not None
    statuses = {c.name: c.status for c in outcome.run.checks}
    assert statuses == {
        "tests/test_cart.py::test_total": Status.PASSED,
        "tests/test_cart.py::test_empty": Status.FAILED,
    }
    assert (root / "out" / "report.html").is_file()
    assert "1 failed" in outcome.output


def test_a_stale_results_file_is_never_read_as_this_run(tmp_path: Path) -> None:
    root = project(tmp_path, CART)
    stale = root / "out" / "results.json"
    stale.parent.mkdir()
    stale.write_text(Run(target="old").to_json(), encoding="utf-8")
    outcome = execute(LocalExecutor(), Job("tests", ("--no-such-option",), root, root / "out"))
    assert outcome.run is None
    assert outcome.exit_code == 4
    assert "--no-such-option" in outcome.output
    assert not stale.exists()


def test_a_run_that_takes_too_long_is_stopped(tmp_path: Path) -> None:
    root = project(tmp_path, "import time\n\ndef test_slow():\n    time.sleep(60)\n")
    started = time.perf_counter()
    outcome = execute(LocalExecutor(), Job("tests", (), root, root / "out", timeout_s=2))
    assert time.perf_counter() - started < 30
    assert outcome.timed_out
    assert outcome.exit_code is None
    assert outcome.run is None


def test_extra_environment_reaches_the_tests(tmp_path: Path) -> None:
    root = project(
        tmp_path, "import os\n\ndef test_env():\n    assert os.environ['SHOP'] == 'open'\n"
    )
    job = Job("tests", (), root, root / "out", env={"SHOP": "open"})
    outcome = execute(LocalExecutor(), job)
    assert outcome.run is not None
    assert outcome.run.verdict is Status.PASSED


def test_commands_for_tests_and_checks() -> None:
    tests = command_for(Job("tests", ("tests", "-k", "cart"), report_dir=Path("r")), "py")
    assert tests == ["py", "-m", "pytest", "tests", "-k", "cart", "--qa-report=r", "--color=no"]
    check = command_for(Job("check", ("https://example.com",), report_dir=Path("r")), "py")
    assert check == ["py", "-m", "prodigyqa.cli", "check", "https://example.com", "--report", "r"]


class Recording:
    """An executor that records the order of its steps, and can fail in run()."""

    name = "recording"

    def __init__(self, fail: bool = False) -> None:
        self.steps: list[str] = []
        self.fail = fail

    def start(self, job: Job) -> None:
        self.steps.append("start")

    def run(self) -> int | None:
        self.steps.append("run")
        if self.fail:
            msg = "the pod was evicted"
            raise RuntimeError(msg)
        return 0

    def collect(self) -> Outcome:
        self.steps.append("collect")
        return Outcome(run=Run(), exit_code=0)

    def stop(self) -> None:
        self.steps.append("stop")


def test_execute_runs_the_four_steps_in_order_and_always_stops() -> None:
    ok = Recording()
    assert isinstance(ok, Executor)
    assert execute(ok, Job("tests")).exit_code == 0
    assert ok.steps == ["start", "run", "collect", "stop"]

    broken = Recording(fail=True)
    with pytest.raises(RuntimeError, match="evicted"):
        execute(broken, Job("tests"))
    assert broken.steps == ["start", "run", "stop"]


def test_local_steps_need_a_job_first() -> None:
    with pytest.raises(RuntimeError, match="Call start"):
        LocalExecutor().run()
    LocalExecutor().stop()  # nothing started, nothing to clean up


def test_executors_are_found_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(get_executor(), LocalExecutor)
    assert get_executor("local").python == sys.executable  # type: ignore[attr-defined]

    def fake_entry_points(group: str) -> list[EntryPoint]:
        assert group == ENTRY_POINT_GROUP
        return [
            EntryPoint("recording", "tests.test_executor:Recording", group),
            EntryPoint("broken", "builtins:object", group),
        ]

    monkeypatch.setattr(executor_module, "entry_points", fake_entry_points)
    found: Any = get_executor("recording")
    assert isinstance(found, Recording)
    with pytest.raises(LookupError, match="does not have start, run, collect and stop"):
        get_executor("broken")
    with pytest.raises(LookupError, match="Installed executors: broken, local, recording"):
        get_executor("kubernetes")


def test_options_reach_the_executor_and_wrong_ones_say_so() -> None:
    assert get_executor("local", python="py3").python == "py3"  # type: ignore[attr-defined]
    with pytest.raises(ExecutorError, match="can't take those options"):
        get_executor("local", image="python:3.12")
    assert {"docker", "local"} <= set(executor_names())
    assert isinstance(get_executor("docker", image="python:3.12"), DockerExecutor)


def test_check_commands_can_put_the_report_elsewhere() -> None:
    job = Job("check", ("--code",), report_dir=Path("C:/r"))
    assert command_for(job, "python", report="r")[-2:] == ["--report", "r"]

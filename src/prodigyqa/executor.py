"""Where a run happens: one small contract, so tests never know where they run.

An :class:`Executor` takes a :class:`Job` (run these tests, or this
``prodigyqa check``), runs it somewhere, and hands back the :class:`Run` that
landed in ``results.json``. Every executor goes through the same four steps:

* ``start(job)``: get a place ready, such as a fresh process or a pod;
* ``run()``: run the job there and return its exit code, or ``None`` if it
  ran out of time;
* ``collect()``: bring ``results.json`` back into ``job.report_dir`` and
  return what happened;
* ``stop()``: clean up, always, even after an error.

:func:`execute` does all four in order. prodigyqa ships :class:`LocalExecutor`,
which runs the job in a new Python process on this machine. A new process
matters: a long-lived caller such as the MCP server would otherwise keep
running the code it imported first, not the code an agent just changed.

Other backends, such as a Kubernetes Job, register under the
``prodigyqa.executors`` entry-point group and are found by
:func:`get_executor`.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from pathlib import Path
from typing import IO, TYPE_CHECKING, Literal, Protocol, runtime_checkable

from prodigyqa.results import Run

if TYPE_CHECKING:
    from collections.abc import Mapping

ENTRY_POINT_GROUP = "prodigyqa.executors"
_OUTPUT_TAIL = 8_000

JobKind = Literal["tests", "check"]


@dataclass(frozen=True)
class Job:
    """What to run, and where its results should end up.

    Attributes:
        kind: ``"tests"`` runs pytest with prodigyqa's plugin; ``"check"`` runs
            ``prodigyqa check``.
        args: Arguments after ``pytest`` or ``prodigyqa check``, one per item.
            Nothing goes through a shell.
        cwd: The project directory to run in.
        report_dir: Where ``report.html``, ``results.json`` and ``junit.xml``
            must be when the job is collected.
        env: Extra environment variables, on top of the caller's own.
        timeout_s: How long the job may run before it is stopped.
    """

    kind: JobKind
    args: tuple[str, ...] = ()
    cwd: Path = field(default_factory=Path.cwd)
    report_dir: Path = Path("prodigyqa-report")
    env: Mapping[str, str] = field(default_factory=dict)
    timeout_s: float = 600.0


@dataclass(frozen=True)
class Outcome:
    """What came back from a job.

    Attributes:
        run: The run read from ``results.json``, or ``None`` when the job wrote
            none (pytest could not start, or the job ran out of time).
        exit_code: The process's exit code, or ``None`` when it was stopped.
        output: The last part of what the job printed, for when ``run`` is ``None``.
        timed_out: Whether the job was stopped for running too long.
        duration_s: How long the job took.
    """

    run: Run | None
    exit_code: int | None
    output: str = ""
    timed_out: bool = False
    duration_s: float = 0.0


@runtime_checkable
class Executor(Protocol):
    """Runs a :class:`Job` somewhere. See the module docstring for the four steps."""

    name: str

    def start(self, job: Job) -> None:
        """Get a place ready to run ``job``."""

    def run(self) -> int | None:
        """Run the job; return its exit code, or ``None`` if it ran out of time."""

    def collect(self) -> Outcome:
        """Put the results in ``job.report_dir`` and return what happened."""

    def stop(self) -> None:
        """Clean up. Called once, after everything else, even after an error."""


def execute(executor: Executor, job: Job) -> Outcome:
    """Start, run, collect and stop, in that order, and return the outcome."""
    executor.start(job)
    try:
        executor.run()
        return executor.collect()
    finally:
        executor.stop()


def command_for(job: Job, python: str = sys.executable) -> list[str]:
    """The command line that runs ``job`` with ``python``."""
    report = str(job.report_dir)
    if job.kind == "tests":
        return [python, "-m", "pytest", *job.args, f"--qa-report={report}", "--color=no"]
    return [python, "-m", "prodigyqa.cli", "check", *job.args, "--report", report]


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    """Stop a process and everything it started, such as browsers or servers."""
    if process.poll() is not None:
        return
    if os.name == "nt":  # pragma: no cover - exercised on the Windows CI jobs
        subprocess.run(  # noqa: S603 - fixed argv
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],  # noqa: S607 - a Windows tool
            capture_output=True,
            check=False,
        )
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


class LocalExecutor:
    """Runs a job in a new Python process on this machine, the same interpreter as now."""

    name = "local"

    def __init__(self, python: str = sys.executable) -> None:
        self.python = python
        self._job: Job | None = None
        self._log: IO[bytes] | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._exit_code: int | None = None
        self._timed_out = False
        self._started = 0.0
        self._took = 0.0

    def start(self, job: Job) -> None:
        """Clear old results so a stale ``results.json`` is never read as this run's."""
        self._job = job
        results = Path(job.cwd, job.report_dir, "results.json")
        results.unlink(missing_ok=True)
        self._log = tempfile.TemporaryFile()  # noqa: SIM115 - closed in stop()

    def run(self) -> int | None:
        """Run the job and wait for it, stopping it at the time limit."""
        job = self._require_job()
        own_group: dict[str, object] = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
            if os.name == "nt"
            else {"start_new_session": True}
        )
        self._started = time.perf_counter()
        self._process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            command_for(job, self.python),
            cwd=job.cwd,
            env={**os.environ, "PYTHONUNBUFFERED": "1", **job.env},
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=subprocess.STDOUT,
            **own_group,  # type: ignore[call-overload]
        )
        try:
            self._exit_code = self._process.wait(timeout=job.timeout_s)
        except subprocess.TimeoutExpired:
            self._timed_out = True
            _kill_tree(self._process)
            self._exit_code = None
        self._took = time.perf_counter() - self._started
        return self._exit_code

    def collect(self) -> Outcome:
        """Read ``results.json``; it is already in ``job.report_dir``."""
        job = self._require_job()
        results = Path(job.cwd, job.report_dir, "results.json")
        run = Run.load(results) if results.is_file() and not self._timed_out else None
        return Outcome(
            run=run,
            exit_code=self._exit_code,
            output=self._output(),
            timed_out=self._timed_out,
            duration_s=round(self._took, 3),
        )

    def stop(self) -> None:
        """Stop the process if it is still running, and close the log."""
        if self._process is not None:
            _kill_tree(self._process)
        if self._log is not None:
            self._log.close()

    def _output(self) -> str:
        if self._log is None or self._log.closed:
            return ""
        self._log.seek(0)
        text = self._log.read().decode("utf-8", errors="replace")
        return text[-_OUTPUT_TAIL:]

    def _require_job(self) -> Job:
        if self._job is None:
            msg = "Call start(job) first, or use execute(executor, job)."
            raise RuntimeError(msg)
        return self._job


def get_executor(name: str = "local") -> Executor:
    """Find an executor by name: ``local``, or one registered by another package.

    Raises:
        LookupError: When no executor has that name. The message lists the ones there are.
    """
    if name == LocalExecutor.name:
        return LocalExecutor()
    found = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
    if name not in found:
        names = ", ".join(sorted({LocalExecutor.name, *found}))
        msg = f"No executor called {name!r}. Installed executors: {names}."
        raise LookupError(msg)
    executor = found[name].load()()
    if not isinstance(executor, Executor):
        msg = f"The {name!r} executor does not have start, run, collect and stop."
        raise LookupError(msg)
    return executor

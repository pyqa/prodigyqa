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

Other backends register under the ``prodigyqa.executors`` entry-point group
and are found by :func:`get_executor`. prodigyqa registers ``docker`` itself
(:class:`prodigyqa.container.DockerExecutor`); a Kubernetes Job or a device
cloud plugs in the same way.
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
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from prodigyqa.results import Run

if TYPE_CHECKING:
    from collections.abc import Mapping

ENTRY_POINT_GROUP = "prodigyqa.executors"
_OUTPUT_TAIL = 8_000

JobKind = Literal["tests", "check"]


class ExecutorError(RuntimeError):
    """An executor can't run the job: its tool is missing, or a setting is wrong."""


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


def command_for(job: Job, python: str = sys.executable, report: str | None = None) -> list[str]:
    """The command line that runs ``job`` with ``python``.

    ``report`` overrides where the job writes its report, for an executor whose
    files sit at another path, such as inside a container.
    """
    report = report or str(job.report_dir)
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


@dataclass(frozen=True)
class Ran:
    """What one command did: its exit code (``None`` if stopped), output tail and time."""

    exit_code: int | None
    output: str = ""
    timed_out: bool = False
    duration_s: float = 0.0


def run_command(
    argv: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    timeout_s: float = 600.0,
) -> Ran:
    """Run a command with no shell, in its own process group, and wait for it.

    Output goes to a file rather than a pipe, so a chatty process can't fill the
    pipe and hang. At the time limit, the process and everything it started are
    stopped. Only the last 8000 characters of output are kept.
    """
    own_group: dict[str, object] = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
        if os.name == "nt"
        else {"start_new_session": True}
    )
    with tempfile.TemporaryFile() as log:
        started = time.perf_counter()
        process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            argv,
            cwd=cwd,
            env={**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})},
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            **own_group,  # type: ignore[call-overload]
        )
        timed_out = False
        try:
            code: int | None = process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out, code = True, None
        finally:
            _kill_tree(process)
        took = time.perf_counter() - started
        log.seek(0)
        output = log.read().decode("utf-8", errors="replace")[-_OUTPUT_TAIL:]
    return Ran(code, output, timed_out, round(took, 3))


class LocalExecutor:
    """Runs a job in a new Python process on this machine, the same interpreter as now."""

    name = "local"

    def __init__(self, python: str = sys.executable) -> None:
        self.python = python
        self._job: Job | None = None
        self._ran: Ran | None = None

    def start(self, job: Job) -> None:
        """Clear old results so a stale ``results.json`` is never read as this run's."""
        self._job = job
        self._ran = None
        Path(job.cwd, job.report_dir, "results.json").unlink(missing_ok=True)

    def run(self) -> int | None:
        """Run the job and wait for it, stopping it at the time limit."""
        job = self._require_job()
        self._ran = run_command(
            command_for(job, self.python), cwd=job.cwd, env=job.env, timeout_s=job.timeout_s
        )
        return self._ran.exit_code

    def collect(self) -> Outcome:
        """Read ``results.json``; it is already in ``job.report_dir``."""
        job = self._require_job()
        ran = self._ran or Ran(exit_code=None)
        results = Path(job.cwd, job.report_dir, "results.json")
        run = Run.load(results) if results.is_file() and not ran.timed_out else None
        return Outcome(run, ran.exit_code, ran.output, ran.timed_out, ran.duration_s)

    def stop(self) -> None:
        """Nothing to clean up: :func:`run_command` stops the process before it returns."""

    def _require_job(self) -> Job:
        if self._job is None:
            msg = "Call start(job) first, or use execute(executor, job)."
            raise RuntimeError(msg)
        return self._job


def executor_names() -> list[str]:
    """The names :func:`get_executor` knows: ``local`` and every registered one."""
    return sorted({LocalExecutor.name, *(ep.name for ep in entry_points(group=ENTRY_POINT_GROUP))})


def get_executor(name: str = "local", **options: Any) -> Executor:
    """Find an executor by name and start it with ``options``.

    ``name`` is ``local``, ``docker`` or one registered by another package.
    ``options`` are the executor's own settings, such as ``image`` for
    ``docker``; they usually come from ``[tool.prodigyqa.executor]``.

    Raises:
        LookupError: When no executor has that name. The message lists the ones there are.
        ExecutorError: When the executor doesn't take those options.
    """
    found = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
    if name != LocalExecutor.name and name not in found:
        msg = f"No executor called {name!r}. Installed executors: {', '.join(executor_names())}."
        raise LookupError(msg)
    factory = LocalExecutor if name == LocalExecutor.name else found[name].load()
    try:
        executor = factory(**options)
    except TypeError as exc:
        msg = f"The {name!r} executor can't take those options: {exc}"
        raise ExecutorError(msg) from exc
    if not isinstance(executor, Executor):
        msg = f"The {name!r} executor does not have start, run, collect and stop."
        raise LookupError(msg)
    return executor

"""Run a job in a container, so every run starts from the same image.

.. code-block:: toml

    [tool.prodigyqa.executor]
    name = "docker"
    image = "ghcr.io/acme/shop-tests:latest"   # has Python, prodigyqa and a browser
    env = ["SHOP_TOKEN"]                       # passed in by name, never by value

``docker run`` mounts the project at ``/work``, runs the job there as your
user, and leaves the report in the project's report directory, where
:meth:`DockerExecutor.collect` reads it like :class:`~prodigyqa.executor.LocalExecutor`
does. The container is removed when the job ends, even when it ran out of
time. ``engine = "podman"`` uses Podman instead, which takes the same commands.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any

from prodigyqa.executor import ExecutorError, Job, Outcome, Ran, command_for, run_command
from prodigyqa.results import Run

_WORK = "/work"


def _names(value: Any, key: str) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
        msg = f"The docker executor's {key} must be a list of strings."
        raise ExecutorError(msg)
    return tuple(value)


class DockerExecutor:
    """Runs a job with ``docker run`` (or ``podman run``) in a fresh container.

    Args:
        image: The image to run. It needs Python and prodigyqa, and a browser
            for browser tests or URL checks.
        python: The Python command inside the image.
        engine: ``docker``, ``podman`` or another command that takes
            ``run --rm``, ``rm -f``, ``-v``, ``-w``, ``-e`` and ``--user``.
        env: Names of environment variables to pass in. Only the names go on
            the command line; the values stay in the environment.
        run_args: More ``docker run`` arguments, like ``["--network", "host"]``
            so a check can reach ``localhost`` on this machine.
    """

    name = "docker"

    def __init__(
        self,
        image: str = "",
        python: str = "python",
        engine: str = "docker",
        env: Any = (),
        run_args: Any = (),
    ) -> None:
        if not image:
            msg = 'The docker executor needs an image, like image = "python:3.12" in the config.'
            raise ExecutorError(msg)
        self.image = image
        self.python = python
        self.engine = engine
        self.env = _names(env, "env")
        self.run_args = _names(run_args, "run_args")
        self._job: Job | None = None
        self._ran: Ran | None = None
        self._container = ""

    def start(self, job: Job) -> None:
        """Check the engine is installed and the report directory is in the project."""
        if shutil.which(self.engine) is None:
            msg = (
                f"{self.engine} is not installed or not on the PATH, so the job can't "
                "run in a container. Install it, or run without an executor."
            )
            raise ExecutorError(msg)
        report = Path(job.cwd, job.report_dir).resolve()
        if not report.is_relative_to(Path(job.cwd).resolve()):
            msg = (
                f"The report directory {job.report_dir} is outside the project, which is "
                "all the container can see. Use a report directory inside the project."
            )
            raise ExecutorError(msg)
        report.joinpath("results.json").unlink(missing_ok=True)
        self._job = job
        self._ran = None
        self._container = f"prodigyqa-{secrets.token_hex(4)}"

    def command(self) -> list[str]:
        """The ``docker run`` command line for the job :meth:`start` was given."""
        job = self._require_job()
        cwd = Path(job.cwd).resolve()
        report = Path(job.cwd, job.report_dir).resolve().relative_to(cwd).as_posix()
        argv = [self.engine, "run", "--rm", "--name", self._container]
        argv += ["-v", f"{cwd}:{_WORK}", "-w", _WORK]
        if hasattr(os, "getuid"):  # files written in the mount stay yours on Linux and macOS
            argv += ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
        for name in sorted({"PYTHONUNBUFFERED", *job.env, *self.env}):
            argv += ["-e", name]
        argv += [*self.run_args, self.image]
        return argv + command_for(job, self.python, report=report or ".")

    def run(self) -> int | None:
        """Run the container and wait, stopping it at the time limit."""
        job = self._require_job()
        self._ran = run_command(self.command(), cwd=job.cwd, env=job.env, timeout_s=job.timeout_s)
        return self._ran.exit_code

    def collect(self) -> Outcome:
        """Read ``results.json``: the mount already put it in the report directory."""
        job = self._require_job()
        ran = self._ran or Ran(exit_code=None)
        results = Path(job.cwd, job.report_dir, "results.json")
        run = Run.load(results) if results.is_file() and not ran.timed_out else None
        return Outcome(run, ran.exit_code, ran.output, ran.timed_out, ran.duration_s)

    def stop(self) -> None:
        """Remove the container, which is still running if the job ran out of time."""
        if not self._container:
            return
        # Best effort: --rm has usually removed it already, so a failure here is fine.
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(  # noqa: S603 - fixed argv, no shell
                [self.engine, "rm", "-f", self._container],
                capture_output=True,
                check=False,
                timeout=60,
            )

    def _require_job(self) -> Job:
        if self._job is None:
            msg = "Call start(job) first, or use execute(executor, job)."
            raise RuntimeError(msg)
        return self._job

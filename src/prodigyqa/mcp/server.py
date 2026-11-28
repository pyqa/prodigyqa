"""prodigyqa as an MCP server, so a coding agent can check its own work.

Start it with ``prodigyqa mcp`` (stdio). An agent that edits code can then run
the tests, see what failed, read why, and check every NFR, through four tools:

* ``run_tests``: run pytest with prodigyqa's plugin and get a short verdict;
* ``check``: run ``prodigyqa check`` (pages, MCP servers, tests, every NFR);
* ``list_failures``: what needs attention in the latest run, a page at a time;
* ``get_failure``: one check in full: traceback, findings, evidence and a hint.

The agent gets exactly what a person gets: each run is the same command a
person would type, its report lands in the project's ``prodigyqa-report``, and
``list_failures`` reads the latest ``results.json`` even when a person ran it.

Every run is a new process through an :class:`~prodigyqa.executor.Executor`,
so the tests always see the code as it is now. Arguments never go through a
shell, test paths must stay inside the project, and nothing that looks like a
pytest option is accepted as a path.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import anyio.to_thread
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from prodigyqa.config import Config, load_config
from prodigyqa.executor import Executor, Job, Outcome, execute, get_executor
from prodigyqa.results import CheckResult, Run

if TYPE_CHECKING:
    from collections.abc import Callable

INSTRUCTIONS = """\
prodigyqa runs this project's tests and quality checks. After you change code,
call run_tests (all tests, or the paths you touched). If the verdict is not
passed, call get_failure with a name from the failures list, fix the code, and
run again. Fix the code under test, not the test, unless the test is wrong;
never weaken or delete an assertion to make a run pass. Call check before you
finish to cover every NFR: performance, accessibility, security, reliability.
"""

_PAGE = 20
_TEXT_LIMIT = 6_000
_SUMMARY_FAILURES = 10
_NODE = re.compile(r"^[^-][^\x00]*$")


class FailureLine(BaseModel):
    """One check that needs attention, short enough to scan."""

    name: str = Field(description="Pass this to get_failure for the details.")
    status: str = Field(description="failed, errored or warned.")
    category: str = Field(description="functional, performance, accessibility, security, ...")
    message: str
    file: str = Field("", description="The test file, when the check is a test.")


class RunSummary(BaseModel):
    """The verdict of one run and what to look at first."""

    verdict: str = Field(description="passed, warned or failed. Errors count as failed.")
    counts: dict[str, int] = Field(description="Checks per status.")
    duration_s: float
    failures: list[FailureLine] = Field(description="The most urgent checks, up to 10.")
    more: int = Field(description="How many more need attention; see list_failures.")
    report: str = Field(description="The HTML report a person can open.")
    next_step: str


class FailurePage(BaseModel):
    """A page of the checks that need attention in the latest run."""

    total: int
    offset: int
    failures: list[FailureLine]
    next_offset: int | None = Field(description="Pass as offset for the next page, if any.")


class EvidenceItem(BaseModel):
    """Something recorded with a check: a traceback, a log, a file."""

    kind: str
    name: str
    text: str = Field("", description="Shortened to the last 6000 characters when long.")
    path: str = ""


class FindingItem(BaseModel):
    """One problem a check found."""

    rule: str
    message: str
    severity: str
    where: str = ""
    hint: str = ""


class FailureDetail(BaseModel):
    """Everything about one check, to work out a fix."""

    name: str
    status: str
    category: str
    target: str
    message: str
    hint: str
    gate: bool = Field(description="Whether this check can fail the run.")
    metrics: dict[str, float]
    findings: list[FindingItem]
    evidence: list[EvidenceItem]
    rerun: str = Field(description="How to run just this check again.")


def _clip(text: str) -> str:
    if len(text) <= _TEXT_LIMIT:
        return text
    return f"[first {len(text) - _TEXT_LIMIT} characters cut]\n" + text[-_TEXT_LIMIT:]


def _is_test(check: CheckResult) -> bool:
    return "::" in check.name or check.name.endswith(".py")


def _line(check: CheckResult) -> FailureLine:
    return FailureLine(
        name=check.name,
        status=check.status.value,
        category=check.category.value,
        message=check.message.splitlines()[0][:300] if check.message else "",
        file=check.name.split("::", 1)[0] if _is_test(check) else "",
    )


def _attention(run: Run) -> list[CheckResult]:
    return [c for c in run.sorted_checks() if c.needs_action]


class Project:
    """The project the server works on: where it is, its config, and its latest run."""

    def __init__(
        self,
        root: Path | None = None,
        executor: Callable[[], Executor] = get_executor,
    ) -> None:
        self.config: Config = load_config(root)
        self.root = (root or self.config.base).resolve()
        self.report_dir = (self.root / self.config.report).resolve()
        self._executor = executor
        self._lock = threading.Lock()
        self.latest: Run | None = None

    # -- arguments ------------------------------------------------------------

    def test_path(self, value: str) -> str:
        """Check a test path or node id, such as ``tests/test_cart.py::test_total``."""
        if not value or not _NODE.match(value):
            msg = f"{value!r} is not a test path. Give a file, folder or node id, not an option."
            raise ToolError(msg)
        file = value.split("::", 1)[0]
        resolved = (self.root / file).resolve()
        if not resolved.is_relative_to(self.root):
            msg = f"{value!r} is outside the project ({self.root})."
            raise ToolError(msg)
        if not resolved.exists():
            msg = f"{file!r} does not exist in {self.root}. Paths are relative to the project."
            raise ToolError(msg)
        return value

    # -- running --------------------------------------------------------------

    def execute(self, job: Job) -> Run:
        """Run one job at a time and keep its run as the latest."""
        with self._lock:
            outcome = execute(self._executor(), job)
        run = self._run_from(outcome, job)
        self.latest = run
        return run

    def _run_from(self, outcome: Outcome, job: Job) -> Run:
        if outcome.timed_out:
            msg = (
                f"The run took longer than {job.timeout_s:g} s and was stopped. "
                "Run fewer tests (give paths or a keyword) or raise timeout_s.\n"
                f"Last output:\n{_clip(outcome.output)}"
            )
            raise ToolError(msg)
        if outcome.run is None:
            msg = (
                f"The run wrote no results (exit code {outcome.exit_code}). "
                f"Its output:\n{_clip(outcome.output)}"
            )
            raise ToolError(msg)
        return outcome.run

    def summary(self, run: Run, duration_s: float = 0.0) -> RunSummary:
        """The short answer an agent reads first."""
        attention = _attention(run)
        if not run.checks:
            step = "No tests or checks ran. Check the paths, keyword or marker."
        elif not attention:
            step = "Nothing needs attention."
        else:
            step = "Call get_failure with a name below to see why, then fix and run again."
        return RunSummary(
            verdict=run.verdict.value,
            counts={k: v for k, v in run.summary.items() if v},
            duration_s=duration_s,
            failures=[_line(c) for c in attention[:_SUMMARY_FAILURES]],
            more=max(0, len(attention) - _SUMMARY_FAILURES),
            report=str(self.report_dir / "report.html"),
            next_step=step,
        )

    def latest_run(self) -> Run:
        """The latest run: this server's, or the one a person left in the report folder."""
        results = self.report_dir / "results.json"
        if results.is_file():
            return Run.load(results)
        if self.latest is not None:
            return self.latest
        msg = "There is no run yet. Call run_tests or check first."
        raise ToolError(msg)

    def detail(self, name: str) -> FailureDetail:
        """Everything about one check in the latest run."""
        run = self.latest_run()
        matches = [c for c in run.checks if c.name == name]
        if not matches:
            close = [c.name for c in _attention(run) if name.lower() in c.name.lower()][:5]
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            msg = f"No check called {name!r} in the latest run.{hint}"
            raise ToolError(msg)
        check = sorted(matches, key=lambda c: c.needs_action, reverse=True)[0]
        return FailureDetail(
            name=check.name,
            status=check.status.value,
            category=check.category.value,
            target=check.target,
            message=check.message,
            hint=check.hint,
            gate=check.gate,
            metrics=check.metrics,
            findings=[
                FindingItem(
                    rule=f.rule,
                    message=f.message,
                    severity=f.severity.value,
                    where=f.where,
                    hint=f.hint,
                )
                for f in check.findings[:_PAGE]
            ],
            evidence=[
                EvidenceItem(
                    kind=e.kind,
                    name=e.name,
                    text=_clip(e.data if isinstance(e.data, str) else _json(e.data)),
                    path=e.path or "",
                )
                for e in check.evidence
            ],
            rerun=(
                f"run_tests with paths=[{check.name!r}]"
                if _is_test(check)
                else "check, with the same urls"
            ),
        )


def _json(value: Any) -> str:
    import json

    return "" if value is None else json.dumps(value, indent=1, ensure_ascii=False)


def build_server(project: Project | None = None) -> MCPServer:
    """The MCP server for one project. ``prodigyqa mcp`` runs it over stdio."""
    from prodigyqa import __version__

    project = project or Project()
    server = MCPServer("prodigyqa", version=__version__, instructions=INSTRUCTIONS)

    @server.tool(
        title="Run tests",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False),
    )
    async def run_tests(
        paths: Annotated[
            list[str], Field(description="Files, folders or node ids. Empty runs every test.")
        ] = [],  # noqa: B006 - pydantic copies defaults
        keyword: Annotated[str, Field(description="Only tests matching this -k expression.")] = "",
        marker: Annotated[str, Field(description="Only tests matching this -m expression.")] = "",
        last_failed: Annotated[
            bool, Field(description="Only the tests that failed last time.")
        ] = False,
        timeout_s: Annotated[
            float, Field(gt=0, le=3600, description="Stop after this long.")
        ] = 600,
    ) -> RunSummary:
        """Run the project's tests with pytest and return the verdict and what failed.

        A failing test is a normal result here, not an error. Every run starts a
        new process, so it tests the code as it is on disk now.
        """
        args = [project.test_path(p) for p in paths]
        if keyword:
            args += ["-k", keyword]
        if marker:
            args += ["-m", marker]
        if last_failed:
            args.append("--last-failed")
        job = Job("tests", tuple(args), project.root, project.report_dir, timeout_s=timeout_s)
        return await _summarise(project, job)

    @server.tool(
        title="Check every NFR",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, open_world_hint=True
        ),
    )
    async def check(
        urls: Annotated[
            list[str], Field(description="Pages to check. Empty uses urls from the config.")
        ] = [],  # noqa: B006
        tests: Annotated[
            list[str], Field(description="Test paths to run in the same check, if any.")
        ] = [],  # noqa: B006
        code: Annotated[
            bool,
            Field(
                description=(
                    "Also check the project's files: config, deploy files, migrations, "
                    "secrets and dependency vulnerabilities. Always on when nothing else is set."
                )
            ),
        ] = False,
        timeout_s: Annotated[
            float, Field(gt=0, le=3600, description="Stop after this long.")
        ] = 900,
    ) -> RunSummary:
        """Check every NFR at once and return one verdict.

        Covers the performance, accessibility, security and reliability of pages,
        the MCP servers and APIs in the config, any tests you name, and the
        project's own files. With nothing given or configured, it checks the files.
        """
        bad = [u for u in urls if not u.startswith(("http://", "https://"))]
        if bad:
            msg = f"URLs must start with http:// or https://: {', '.join(bad)}"
            raise ToolError(msg)
        args: list[str] = list(urls)
        for path in tests:
            args += ["--tests", project.test_path(path)]
        if code:
            args += ["--code", str(project.root)]
        job = Job("check", tuple(args), project.root, project.report_dir, timeout_s=timeout_s)
        return await _summarise(project, job)

    @server.tool(
        title="List what needs attention", annotations=ToolAnnotations(read_only_hint=True)
    )
    def list_failures(
        offset: Annotated[int, Field(ge=0, description="Start here; from next_offset.")] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = _PAGE,
    ) -> FailurePage:
        """List the failed, errored and warned checks of the latest run, most urgent first."""
        attention = _attention(project.latest_run())
        end = offset + limit
        return FailurePage(
            total=len(attention),
            offset=offset,
            failures=[_line(c) for c in attention[offset:end]],
            next_offset=end if end < len(attention) else None,
        )

    @server.tool(title="Explain one failure", annotations=ToolAnnotations(read_only_hint=True))
    def get_failure(
        name: Annotated[str, Field(description="A name from run_tests or list_failures.")],
    ) -> FailureDetail:
        """Show one check of the latest run in full: traceback, findings, evidence, hint."""
        return project.detail(name)

    return server


async def _summarise(project: Project, job: Job) -> RunSummary:
    import time

    started = time.perf_counter()
    run = await anyio.to_thread.run_sync(project.execute, job)
    return project.summary(run, round(time.perf_counter() - started, 3))


def serve(root: Path | None = None) -> None:
    """Run the server over stdio until the client disconnects."""
    build_server(Project(root)).run("stdio")

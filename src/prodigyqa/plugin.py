"""The pytest plugin: every test outcome becomes a check in one :class:`~prodigyqa.results.Run`.

Installed through the ``pytest11`` entry point, so it is active as soon as
prodigyqa is installed and costs nothing until you ask for a report:

.. code-block:: bash

    pytest --qa-report=prodigyqa-report

Results travel through ``report.user_properties``, which pytest-xdist already
ships from workers to the controller, so parallel runs (``-n auto``) produce one
report without extra setup.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from prodigyqa.config import ConfigError, load_config
from prodigyqa.nfr.checks import Thresholds, planned_checks
from prodigyqa.report import ReportFiles, write_report
from prodigyqa.results import URGENCY, Category, CheckResult, Evidence, JSONValue, Run, Status
from prodigyqa.ui.repository import LocatorFileError, Locators

if TYPE_CHECKING:
    from collections.abc import Iterator

    from _pytest.terminal import TerminalReporter

    from prodigyqa.ui import UI

RUN_KEY = pytest.StashKey[Run]()
"""Where the session's :class:`Run` lives in ``config.stash``."""

FILES_KEY = pytest.StashKey[ReportFiles]()
"""Where the written report paths live in ``config.stash``, once written."""

THRESHOLDS_KEY = pytest.StashKey[Thresholds]()
"""The NFR thresholds from ``[tool.prodigyqa.thresholds]``, or the defaults."""

LOCATORS_KEY = pytest.StashKey[Locators]()
"""Named locators from the files listed in ``locators`` in ``[tool.prodigyqa]``."""

_PROPERTY = "prodigyqa"
_MAX_TRACEBACK = 20_000
_PROFILES = ("default", "release")


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register prodigyqa's command-line options and ini settings."""
    group = parser.getgroup("prodigyqa", "prodigyqa reporting and quality gates")
    group.addoption(
        "--qa-report",
        metavar="DIR",
        default=None,
        help="Write report.html, results.json and junit.xml to DIR.",
    )
    group.addoption(
        "--qa-profile",
        choices=_PROFILES,
        default=None,
        help="'default' lets non-gating problems warn; 'release' fails on any warning.",
    )
    group.addoption(
        "--qa-nfr",
        action="store_true",
        default=None,
        help="Check performance, accessibility, security and reliability on every page "
        "the ui fixture opens.",
    )
    parser.addini("qa_report", "Default directory for --qa-report.", default="")
    parser.addini("qa_profile", "Default for --qa-profile.", default="default")
    parser.addini("qa_nfr", "Default for --qa-nfr.", type="bool", default=False)


def _option(config: pytest.Config, name: str) -> str:
    value = config.getoption(f"--qa-{name}")
    return str(value) if value else str(config.getini(f"qa_{name}") or "")


def nfr_enabled(config: pytest.Config) -> bool:
    """Whether --qa-nfr, or ``qa_nfr = true`` in the ini file, is on."""
    flag = config.getoption("--qa-nfr")
    return bool(flag) if flag is not None else bool(config.getini("qa_nfr"))


_PLAYWRIGHT_BASE_URL_WARNING = (
    "ignore:Session-scoped fixtures defined as instance methods are deprecated"
    ":pytest.PytestRemovedIn10Warning"
)


def pytest_configure(config: pytest.Config) -> None:
    """Create the run for this session."""
    # pytest-playwright 0.10 defines its fallback base_url fixture on a class, which
    # pytest 9.2 deprecates. It is not the user's code, so keep it out of their way,
    # including in suites that turn warnings into errors.
    config.addinivalue_line("filterwarnings", _PLAYWRIGHT_BASE_URL_WARNING)
    try:
        settings = load_config(config.rootpath)
        config.stash[THRESHOLDS_KEY] = settings.thresholds
        if settings.locators:
            base = settings.source.parent if settings.source else config.rootpath
            config.stash[LOCATORS_KEY] = Locators.load(*settings.locators, base=base)
    except (ConfigError, LocatorFileError) as exc:
        raise pytest.UsageError(str(exc)) from exc
    profile = _option(config, "profile") or "default"
    if profile not in _PROFILES:
        msg = f"qa_profile must be one of {', '.join(_PROFILES)}, got {profile!r}"
        raise pytest.UsageError(msg)
    target = " ".join(str(a) for a in config.args) if config.args else str(config.rootpath)
    run = Run(target=target, profile=profile)
    config.stash[RUN_KEY] = run
    if not _is_xdist_worker(config):
        config.pluginmanager.register(_Recorder(config, run), "prodigyqa-recorder")


@dataclass
class _Outcome:
    status: Status = Status.PASSED
    message: str = ""
    duration_s: float = 0.0
    evidence: list[Evidence] = field(default_factory=list)


def _crash_message(report: pytest.TestReport) -> str:
    crash = getattr(report.longrepr, "reprcrash", None)
    if crash is not None and getattr(crash, "message", None):
        return str(crash.message).strip().splitlines()[0]
    if isinstance(report.longrepr, tuple):  # skips: (path, lineno, reason)
        return str(report.longrepr[2]).removeprefix("Skipped: ")
    text = report.longreprtext.strip()
    return text.splitlines()[-1] if text else ""


def _payloads(report: pytest.TestReport, kind: str) -> Iterator[dict[str, Any]]:
    for key, value in report.user_properties:
        if key == _PROPERTY and isinstance(value, dict) and value.get("type") == kind:
            yield value


def _is_xdist_worker(config: pytest.Config) -> bool:
    return hasattr(config, "workerinput")


class _Recorder:
    """Per-session state, registered as a plugin object so nested runs stay isolated."""

    def __init__(self, config: pytest.Config, run: Run) -> None:
        self.config = config
        self.run = run
        self.outcomes: dict[str, _Outcome] = {}
        self.pages: dict[tuple[str, str], CheckResult] = {}
        self.visited_by: dict[tuple[str, str], list[str]] = {}

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Record a file that can't be collected, such as one with an import error."""
        if not report.failed:
            return
        text = report.longreprtext
        self.run.add(
            CheckResult(
                name=report.nodeid or "collecting tests",
                category=Category.FUNCTIONAL,
                status=Status.ERRORED,
                target=report.nodeid,
                message=(text.strip().splitlines() or ["collection failed"])[-1],
                hint="The file could not be imported, so none of its tests ran.",
                evidence=[
                    Evidence("traceback", "traceback (collect)", data=text[-_MAX_TRACEBACK:])
                ],
            )
        )

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Fold the setup, call and teardown reports of each test into one check.

        Runs on the controller in xdist runs too, so nothing is lost in parallel.
        """
        outcome = self.outcomes.setdefault(report.nodeid, _Outcome())
        outcome.duration_s += report.duration

        if report.failed:
            if report.when == "call":
                outcome.status = Status.FAILED
            elif outcome.status is not Status.FAILED:
                outcome.status = Status.ERRORED
            outcome.message = outcome.message or _crash_message(report)
            if report.longreprtext:
                outcome.evidence.append(
                    Evidence(
                        "traceback",
                        f"traceback ({report.when})",
                        data=report.longreprtext[-_MAX_TRACEBACK:],
                    )
                )
        elif report.skipped and outcome.status is Status.PASSED:
            outcome.status = Status.SKIPPED
            reason = getattr(report, "wasxfail", None)
            outcome.message = f"expected failure: {reason}" if reason else _crash_message(report)

        if report.when != "teardown":
            return
        del self.outcomes[report.nodeid]
        evidence = [
            *outcome.evidence,
            *(Evidence(**p["evidence"]) for p in _payloads(report, "evidence")),
        ]
        self.run.add(
            CheckResult(
                name=report.nodeid,
                category=Category.FUNCTIONAL,
                status=outcome.status,
                target=report.nodeid,
                message=outcome.message,
                duration_s=round(outcome.duration_s, 3),
                evidence=evidence,
            ),
            *(CheckResult.from_dict(p["result"]) for p in _payloads(report, "check")),
        )
        for payload in _payloads(report, "nfr"):
            self._merge_page_check(CheckResult.from_dict(payload["result"]), report.nodeid)

    def _merge_page_check(self, check: CheckResult, nodeid: str) -> None:
        """Keep one result per check and page: the worst any test saw."""
        key = (check.name, check.target)
        tests = self.visited_by.setdefault(key, [])
        if nodeid not in tests:
            tests.append(nodeid)
        kept = self.pages.get(key)
        if kept is None or URGENCY[check.status] < URGENCY[kept.status]:
            self.pages[key] = check

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Finish the run, write the report, and fail the session if the verdict failed.

        A passing pytest run can still fail here: a non-functional check recorded
        during a test (say, an accessibility gate on a page the test visited)
        counts toward the one verdict.
        """
        for key, check in self.pages.items():
            tests: list[JSONValue] = list(self.visited_by[key])
            check.evidence.append(Evidence("note", "visited by", data=tests))
            self.run.add(check)
        if self.pages or nfr_enabled(self.config):
            self.run.add(*planned_checks(self.run.target))
        self.run.finish()
        directory = _option(self.config, "report")
        if directory:
            files = write_report(self.run, Path(self.config.rootpath, directory))
            self.config.stash[FILES_KEY] = files
        if exitstatus == pytest.ExitCode.OK and self.run.verdict is Status.FAILED:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: TerminalReporter) -> None:
        """Print one line: the verdict, what needs attention, and where the report is."""
        run = self.run
        attention = sum(c.needs_action for c in run.checks)
        verdict = {
            Status.PASSED: "passed",
            Status.WARNED: "passed with warnings",
            Status.FAILED: "failed",
        }[run.verdict]
        parts = [f"prodigyqa: {verdict}" if run.checks else "prodigyqa: no checks ran"]
        if attention:
            parts.append(f"{attention} need{'s' if attention == 1 else ''} attention")
        files = self.config.stash.get(FILES_KEY, None)
        if files is not None:
            parts.append(f"report: {files.html}")
        else:
            parts.append("add --qa-report=prodigyqa-report for the HTML report")
        locators = self.config.stash.get(LOCATORS_KEY, None)
        for names in locators.same_element if locators is not None else []:
            terminalreporter.write_line(
                f"prodigyqa: locators {', '.join(names)} find the same element; "
                "consider keeping one.",
                yellow=True,
            )
        terminalreporter.write_sep(
            "-",
            " | ".join(parts),
            green=run.verdict is Status.PASSED,
            yellow=run.verdict is Status.WARNED,
            red=run.verdict is Status.FAILED,
        )


def _plain(value: dict[str, Any]) -> dict[str, Any]:
    """Reduce to plain JSON types, so pytest-xdist can ship it between processes."""
    plain: dict[str, Any] = json.loads(json.dumps(value, default=str))
    return plain


class QA:
    """The ``qa`` fixture: attach evidence or record extra checks from a test.

    Example:
        .. code-block:: python

            def test_checkout(qa):
                qa.attach("order", data={"id": 42, "total": 9.99})
    """

    def __init__(self, node: pytest.Item) -> None:
        self._node = node

    def attach(
        self, name: str, *, data: Any = None, path: str | None = None, kind: str = "note"
    ) -> None:
        """Attach evidence to this test's result in the report.

        Args:
            name: A short label.
            data: Small JSON-serialisable data, shown inline.
            path: A file inside the report directory, such as a screenshot.
            kind: What sort of evidence it is, for example ``"screenshot"``.
        """
        evidence = _plain({"kind": kind, "name": name, "data": data, "path": path})
        self._node.user_properties.append((_PROPERTY, {"type": "evidence", "evidence": evidence}))

    def record(self, result: CheckResult) -> None:
        """Add a separate check to the run, such as an NFR gate measured in this test."""
        payload = {"type": "check", "result": _plain(result.to_dict())}
        self._node.user_properties.append((_PROPERTY, payload))


@pytest.fixture
def qa(request: pytest.FixtureRequest) -> QA:
    """Attach evidence to the report, or record extra checks, from inside a test."""
    node = request.node
    if not isinstance(node, pytest.Item):  # pragma: no cover - function scope guarantees an item
        msg = "the qa fixture is function-scoped and needs a test item"
        raise TypeError(msg)
    return QA(node)


_UI_INSTALL_HINT = (
    "The ui fixture needs the browser extra. Install it with:\n"
    "    pip install 'prodigyqa[ui]'\n"
    "    playwright install chromium"
)


@pytest.fixture
def ui(request: pytest.FixtureRequest) -> UI:
    """A Playwright page with readable locators, closed for you after the test.

    Built on pytest-playwright's ``page`` fixture, so its options work as usual:
    ``--browser firefox``, ``--headed``, ``--tracing retain-on-failure``.
    """
    try:
        import pytest_playwright  # noqa: F401
    except ImportError:
        installed = False
    else:
        installed = True
    if not installed:
        pytest.fail(_UI_INSTALL_HINT, pytrace=False)

    from prodigyqa.ui import UI

    page = request.getfixturevalue("page")
    locators = request.config.stash.get(LOCATORS_KEY, None)
    if not nfr_enabled(request.config):
        return UI(page, locators=locators)

    from prodigyqa.nfr import check_page
    from prodigyqa.nfr.probe import PageProbe

    probe = PageProbe(page)
    thresholds = request.config.stash.get(THRESHOLDS_KEY, Thresholds())
    node = request.node

    def on_visit(_page: Any, response: Any) -> None:
        for result in check_page(probe.collect(response), thresholds):
            payload = {"type": "nfr", "result": _plain(result.to_dict())}
            node.user_properties.append((_PROPERTY, payload))

    return UI(page, on_visit=on_visit, locators=locators)

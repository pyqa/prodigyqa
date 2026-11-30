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

import contextlib
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from prodigyqa.ai import meter
from prodigyqa.config import BACKENDS, Config, ConfigError, load_config
from prodigyqa.nfr.checks import Thresholds
from prodigyqa.report import ReportFiles, write_report
from prodigyqa.results import URGENCY, Category, CheckResult, Evidence, JSONValue, Run, Status
from prodigyqa.ui.repository import LocatorFileError, Locators
from prodigyqa.visual.check import not_set_up

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from _pytest.terminal import TerminalReporter

    from prodigyqa.api.client import API
    from prodigyqa.auth import SignIns
    from prodigyqa.mcp import MCPSession
    from prodigyqa.ui import UI
    from prodigyqa.ui.selenium import SeleniumUI

RUN_KEY = pytest.StashKey[Run]()
"""Where the session's :class:`Run` lives in ``config.stash``."""

FILES_KEY = pytest.StashKey[ReportFiles]()
"""Where the written report paths live in ``config.stash``, once written."""

THRESHOLDS_KEY = pytest.StashKey[Thresholds]()
"""The NFR thresholds from ``[tool.prodigyqa.thresholds]``, or the defaults."""

LOCATORS_KEY = pytest.StashKey[Locators]()
"""Named locators from the files listed in ``locators`` in ``[tool.prodigyqa]``."""

CONFIG_KEY = pytest.StashKey[Config]()
"""The project's prodigyqa settings, loaded once per session."""

SIGN_INS_KEY = pytest.StashKey["SignIns"]()
"""The sessions saved by ``@sign_in`` for tests marked ``signed_in``, shared by every worker."""

_SIGNED_IN_FOLDER = "prodigyqa-signed-in"

_PROPERTY = "prodigyqa"
_UNSET = object()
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
    group.addoption(
        "--qa-mcp",
        action="append",
        metavar="TARGET",
        default=None,
        help="Test this MCP server (a URL or a command) with the five MCP gates, and give "
        "it to the mcp_server fixture. Repeatable.",
    )
    group.addoption(
        "--qa-api",
        action="append",
        metavar="SPEC",
        default=None,
        help="Fuzz the API this OpenAPI or GraphQL spec describes, with the settings in "
        "[tool.prodigyqa.api]. Repeatable.",
    )
    group.addoption(
        "--qa-backend",
        choices=BACKENDS,
        default=None,
        help="Drive the ui fixture's browser with Playwright (the default) or Selenium.",
    )
    group.addoption(
        "--qa-update-contract",
        action="store_true",
        default=False,
        help="Approve the MCP servers' current tools and schemas as their contract.",
    )
    group.addoption(
        "--qa-update-baselines",
        action="store_true",
        default=False,
        help="Approve the screenshots visual.check() takes now as the visual baselines.",
    )
    parser.addini("qa_report", "Default directory for --qa-report.", default="")
    parser.addini("qa_mcp", "Default for --qa-mcp, one target per line.", type="linelist")
    parser.addini("qa_profile", "Default for --qa-profile.", default="default")
    parser.addini("qa_nfr", "Default for --qa-nfr.", type="bool", default=False)
    parser.addini("qa_backend", "Default for --qa-backend.", default="")


def _option(config: pytest.Config, name: str) -> str:
    value = config.getoption(f"--qa-{name}")
    return str(value) if value else str(config.getini(f"qa_{name}") or "")


def mcp_targets(config: pytest.Config) -> tuple[list[str], Path | None]:
    """MCP servers for this session, and the directory their commands run in.

    ``--qa-mcp`` wins and runs from the current directory; then ``qa_mcp`` in
    the ini file, from the rootdir; then ``servers`` in [tool.prodigyqa.mcp],
    from the config file's directory.
    """
    option = config.getoption("--qa-mcp")
    if option:
        return list(option), None
    ini = config.getini("qa_mcp")
    if ini:
        return list(ini), config.rootpath
    settings = config.stash.get(CONFIG_KEY, None)
    if settings is not None and settings.mcp.servers:
        return list(settings.mcp.servers), settings.base
    return [], None


def api_specs(config: pytest.Config) -> tuple[list[str], Path]:
    """The API specs to fuzz, and the folder their file paths are relative to.

    ``--qa-api`` wins and is read from the current directory; then ``specs`` in
    [tool.prodigyqa.api], read from the config file's folder, but only when
    ``--qa-nfr`` is on.
    """
    option = config.getoption("--qa-api")
    if option:
        return list(option), Path.cwd()
    settings = config.stash.get(CONFIG_KEY, None)
    if settings is not None and settings.api.specs and nfr_enabled(config):
        return list(settings.api.specs), settings.base
    return [], Path.cwd()


def mcp_gated(config: pytest.Config) -> bool:
    """Whether to run the five MCP gates: --qa-mcp or qa_mcp given, or --qa-nfr on."""
    return bool(config.getoption("--qa-mcp") or config.getini("qa_mcp") or nfr_enabled(config))


def backend(config: pytest.Config) -> str:
    """The ui fixture's backend: --qa-backend, then qa_backend, then backend in the config."""
    chosen = config.getoption("--qa-backend") or config.getini("qa_backend")
    if chosen:
        if chosen not in BACKENDS:
            msg = f"qa_backend must be one of {', '.join(BACKENDS)}, got {chosen!r}"
            raise pytest.UsageError(msg)
        return str(chosen)
    settings = config.stash.get(CONFIG_KEY, None)
    return settings.backend if settings is not None else "playwright"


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
    config.addinivalue_line(
        "markers",
        "signed_in(account): start the ui fixture signed in as account, using the sign-in "
        "registered with @sign_in(account). It signs in once per run.",
    )
    try:
        settings = load_config(config.rootpath)
        config.stash[CONFIG_KEY] = settings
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
    if nfr_enabled(config):
        settings = config.stash.get(CONFIG_KEY, None) or Config()
        meter.install(settings.ai.hosts)
    if not _is_xdist_worker(config):
        config.pluginmanager.register(_Recorder(config, run), "prodigyqa-recorder")


def pytest_unconfigure(config: pytest.Config) -> None:
    """Delete the sessions saved for ``signed_in`` tests, so no sign-in outlives the run."""
    if _is_xdist_worker(config):
        return
    factory = getattr(config, "_tmp_path_factory", None)
    base = getattr(factory, "_basetemp", None)
    if base is not None:
        shutil.rmtree(Path(base, _SIGNED_IN_FOLDER), ignore_errors=True)


def _metered(item: pytest.Item) -> Iterator[None]:
    """Record the model API calls made in this phase of the test on the test itself."""
    with meter.recording() as calls:
        try:
            yield
        finally:
            if calls:
                payload = {"type": "ai", "calls": [c.to_dict() for c in calls]}
                item.user_properties.append((_PROPERTY, payload))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item) -> Iterator[None]:
    """Meter model calls in fixtures, when the NFR checks are on."""
    if not nfr_enabled(item.config):
        return (yield)
    with contextlib.contextmanager(_metered)(item):
        return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    """Meter model calls in the test, when the NFR checks are on."""
    if not nfr_enabled(item.config):
        return (yield)
    with contextlib.contextmanager(_metered)(item):
        return (yield)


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
        self.ai_calls: dict[str, list[meter.AICall]] = {}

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
        calls = [meter.AICall.from_dict(c) for p in _payloads(report, "ai") for c in p["calls"]]
        if calls:
            self.ai_calls.setdefault(report.nodeid, []).extend(calls)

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
        compared = any(check.category is Category.VISUAL for check in self.run.checks)
        if (self.pages or nfr_enabled(self.config)) and not compared:
            self.run.add(not_set_up(self.run.target))
        self._check_mcp_servers()
        self._fuzz_apis()
        self._compare_data()
        self._count_ai_cost()
        self.run.finish()
        directory = _option(self.config, "report")
        if directory:
            files = write_report(self.run, Path(self.config.rootpath, directory))
            self.config.stash[FILES_KEY] = files
        if exitstatus == pytest.ExitCode.OK and self.run.verdict is Status.FAILED:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def _check_mcp_servers(self) -> None:
        targets, cwd = mcp_targets(self.config)
        if not targets or not mcp_gated(self.config):
            return
        from prodigyqa.mcp.run import check_targets
        from prodigyqa.mcp.scenarios import ScenarioError
        from prodigyqa.mcp.session import MissingDependencyError

        settings = self.config.stash.get(CONFIG_KEY, None) or Config()
        update = bool(self.config.getoption("--qa-update-contract"))
        try:
            self.run.add(*check_targets(targets, settings, update_contract=update, cwd=cwd))
        except (ScenarioError, MissingDependencyError) as exc:
            self.run.add(
                CheckResult(
                    "mcp-server",
                    Category.RELIABILITY,
                    Status.ERRORED,
                    target=" ".join(targets),
                    message=str(exc),
                )
            )

    def _fuzz_apis(self) -> None:
        specs, cwd = api_specs(self.config)
        if not specs:
            return
        from prodigyqa.api.run import check_apis

        settings = self.config.stash.get(CONFIG_KEY, None) or Config()
        self.run.add(*check_apis(specs, settings.api, settings.thresholds, cwd=cwd))

    def _compare_data(self) -> None:
        """Compare the files in [[tool.prodigyqa.data]], after the tests that write them."""
        settings = self.config.stash.get(CONFIG_KEY, None)
        if settings is None or not settings.data or not nfr_enabled(self.config):
            return
        from prodigyqa.data import check_data

        self.run.add(*check_data(settings.data, settings.base))

    def _count_ai_cost(self) -> None:
        """Add the run's ai-cost check, when any test called a model API."""
        if not self.ai_calls:
            return
        from prodigyqa.ai.check import check_ai_cost

        settings = self.config.stash.get(CONFIG_KEY, None) or Config()
        result = check_ai_cost(self.ai_calls, settings.ai, target=self.run.target)
        if result is not None:
            self.run.add(result)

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


class Visual:
    """The ``visual`` fixture: hold a screenshot to its approved baseline.

    Example:
        .. code-block:: python

            def test_checkout_looks_right(ui, visual):
                ui.open("https://shop.example/checkout")
                visual.check("checkout", mask=["#clock"])
    """

    def __init__(self, request: pytest.FixtureRequest) -> None:
        self._request = request

    def check(
        self, name: str, image: bytes | str | Path | None = None, *, mask: Sequence[str] = ()
    ) -> CheckResult:
        """Compare the ``ui`` page, or ``image``, with the baseline called ``name``.

        Args:
            name: The baseline's name, unique in the project, like ``"checkout"``.
            image: A PNG or an image file to compare instead of the ``ui`` page.
            mask: CSS selectors of parts of the page to leave out, on top of
                ``mask`` in ``[tool.prodigyqa.visual]``.

        Returns:
            The ``visual`` check, also added to the run. A failed check fails the test.
        """
        from prodigyqa.visual.check import CAPTURE_JS, boxes, check_image
        from prodigyqa.visual.compare import read_image

        config = self._request.config
        settings = config.stash.get(CONFIG_KEY, None) or Config()
        update = bool(config.getoption("--qa-update-baselines"))
        raw: Any = ()
        if image is None:
            page = self._request.getfixturevalue("ui").page
            selectors = [*settings.visual.mask, *mask]
            if hasattr(page, "get_screenshot_as_png"):  # a Selenium WebDriver
                raw = page.execute_script(f"return ({CAPTURE_JS})(arguments[0])", selectors)
                png = page.get_screenshot_as_png()
            else:
                raw = page.evaluate(CAPTURE_JS, selectors)
                png = page.screenshot()
        else:
            png = read_image(image)
        report = Path(config.rootpath, _option(config, "report") or settings.report)
        result = check_image(
            name,
            png,
            settings.visual,
            base=settings.base,
            report_dir=report,
            update=update,
            masks=boxes(raw),
        )
        payload = {"type": "check", "result": _plain(result.to_dict())}
        self._request.node.user_properties.append((_PROPERTY, payload))
        if result.status is Status.FAILED:
            pytest.fail(f"visual {name}: {result.message} {result.hint}", pytrace=False)
        return result


@pytest.fixture
def visual(request: pytest.FixtureRequest) -> Visual:
    """Compare the ``ui`` page, or any image, with its approved baseline."""
    return Visual(request)


_API_SPEC_KEY = pytest.StashKey[Any]()
"""The OpenAPI spec the ``api`` fixture checks against, loaded once per session."""


@pytest.fixture
def api(request: pytest.FixtureRequest) -> Iterator[API]:
    """Call your API from a test: timed, and checked against the spec in ``[tool.prodigyqa.api]``.

    Example:
        .. code-block:: python

            def test_item(api):
                api.get("/items/7").expect_status(200).expect_json(name="item 7")
    """
    try:
        import httpx  # noqa: F401
        import jsonschema_rs  # noqa: F401
    except ImportError:
        from prodigyqa.api.client import INSTALL_HINT

        pytest.fail(INSTALL_HINT, pytrace=False)
    from prodigyqa.api.client import API, APIError

    config = request.config
    settings = config.stash.get(CONFIG_KEY, None) or Config()
    cached = config.stash.get(_API_SPEC_KEY, _UNSET)
    try:
        spec: Any = True if cached is _UNSET else cached
        client = API(settings.api, base=settings.base, spec=spec)
    except APIError as exc:
        pytest.fail(f"api fixture: {exc}", pytrace=False)
    if cached is _UNSET:
        config.stash[_API_SPEC_KEY] = client.spec
    try:
        yield client
    finally:
        client.close()
        for result in client.checks(
            request.node.nodeid, slow_ms=settings.thresholds.api_response_ms
        ):
            payload = {"type": "check", "result": _plain(result.to_dict())}
            request.node.user_properties.append((_PROPERTY, payload))


_UI_INSTALL_HINT = (
    "The ui fixture needs the browser extra. Install it with:\n"
    "    pip install 'prodigyqa[ui]'\n"
    "    playwright install chromium"
)


@pytest.fixture
def ui(request: pytest.FixtureRequest) -> UI | SeleniumUI:
    """A browser page with readable locators, closed for you after the test.

    On Playwright (the default) it is built on pytest-playwright's ``page``
    fixture, so its options work as usual: ``--browser firefox``, ``--headed``,
    ``--tracing retain-on-failure``. With ``backend = "selenium"`` or
    ``--qa-backend selenium``, each test gets its own Selenium browser, set up
    from ``[tool.prodigyqa.selenium]``.
    """
    if backend(request.config) == "selenium":
        return _selenium_ui(request)
    try:
        import pytest_playwright  # noqa: F401
    except ImportError:
        installed = False
    else:
        installed = True
    if not installed:
        pytest.fail(_UI_INSTALL_HINT, pytrace=False)

    from prodigyqa.ui import UI

    locators = request.config.stash.get(LOCATORS_KEY, None)
    downloads = _downloads(request)
    account = _signed_in(request)
    if account is None:
        page = request.getfixturevalue("page")
    else:
        page = _signed_in_page(request, account, locators, downloads)
    if not nfr_enabled(request.config):
        return UI(page, locators=locators, downloads=downloads)

    from prodigyqa.nfr.probe import PageProbe

    probe = PageProbe(page)

    def on_visit(_page: Any, response: Any) -> None:
        _record_page(request, probe.collect(response))

    return UI(page, on_visit=on_visit, locators=locators, downloads=downloads)


def _downloads(request: pytest.FixtureRequest) -> Path:
    """The test's own folder for ``ui.download()``, inside pytest's temporary folder."""
    tmp_path: Path = request.getfixturevalue("tmp_path")
    return tmp_path / "downloads"


def _signed_in(request: pytest.FixtureRequest) -> str | None:
    """The account a test's ``signed_in`` marker names, checked, or None without one."""
    marker = request.node.get_closest_marker("signed_in")
    if marker is None:
        return None
    account = marker.args[0] if len(marker.args) == 1 else marker.kwargs.get("account")
    if not isinstance(account, str) or len(marker.args) + len(marker.kwargs) != 1:
        pytest.fail(
            "signed_in takes one account name, like @pytest.mark.signed_in('admin').",
            pytrace=False,
        )
    from prodigyqa.auth import SignInError, sign_in_for

    try:
        sign_in_for(account)
    except SignInError as exc:
        pytest.fail(str(exc), pytrace=False)
    return account


def _sign_ins(config: pytest.Config) -> SignIns:
    """The run's saved sessions, in one folder that every pytest-xdist worker shares."""
    from prodigyqa.auth import SignIns

    sign_ins = config.stash.get(SIGN_INS_KEY, None)
    if sign_ins is None:
        factory: pytest.TempPathFactory = getattr(config, "_tmp_path_factory")  # noqa: B009
        base = factory.getbasetemp()
        if _is_xdist_worker(config):
            base = base.parent  # each worker's folder sits in the controller's
        sign_ins = SignIns(base / _SIGNED_IN_FOLDER)
        config.stash[SIGN_INS_KEY] = sign_ins
    return sign_ins


def _signed_in_page(
    request: pytest.FixtureRequest, account: str, locators: Locators | None, downloads: Path
) -> Any:
    """A Playwright page that starts from ``account``'s saved session, signing in if needed."""
    from prodigyqa.auth import SignInError, playwright_state
    from prodigyqa.ui import UI

    new_context = request.getfixturevalue("new_context")

    def make() -> dict[str, Any]:
        return playwright_state(
            new_context, account, lambda page: UI(page, locators=locators, downloads=downloads)
        )

    try:
        state = _sign_ins(request.config).state(account, make)
    except SignInError as exc:
        pytest.fail(str(exc), pytrace=False)
    return new_context(storage_state=state).new_page()


def _sign_in_selenium(request: pytest.FixtureRequest, ui: SeleniumUI, account: str) -> None:
    """Sign a Selenium test in: on ``ui``'s browser the first time, then from the saved session."""
    from prodigyqa.auth import SignInError, restore_selenium_state, selenium_state, sign_in_for

    driver = ui.driver
    signed_in_here = False

    def make() -> dict[str, Any]:
        nonlocal signed_in_here
        sign_in_for(account)(ui)
        signed_in_here = True
        state = selenium_state(driver)
        driver.get("about:blank")
        return state

    try:
        state = _sign_ins(request.config).state(account, make)
        if not signed_in_here:
            restore_selenium_state(driver, state)
    except SignInError as exc:
        pytest.fail(str(exc), pytrace=False)


def _record_page(request: pytest.FixtureRequest, visit: Any) -> None:
    from prodigyqa.nfr import check_page

    thresholds = request.config.stash.get(THRESHOLDS_KEY, Thresholds())
    for result in check_page(visit, thresholds):
        payload = {"type": "nfr", "result": _plain(result.to_dict())}
        request.node.user_properties.append((_PROPERTY, payload))


def _selenium_ui(request: pytest.FixtureRequest) -> SeleniumUI:
    try:
        import selenium  # noqa: F401
    except ImportError:
        from prodigyqa.ui.selenium import INSTALL_HINT

        pytest.fail(INSTALL_HINT, pytrace=False)
    from prodigyqa.ui.selenium import SeleniumUI, start_driver

    settings = request.config.stash.get(CONFIG_KEY, None) or Config()
    downloads = _downloads(request)
    driver = start_driver(settings.selenium, downloads=downloads)
    request.addfinalizer(driver.quit)
    locators = request.config.stash.get(LOCATORS_KEY, None)
    timeout = settings.selenium.timeout_s
    account = _signed_in(request)
    if account is not None:
        plain = SeleniumUI(driver, timeout_s=timeout, locators=locators, downloads=downloads)
        _sign_in_selenium(request, plain, account)
    if not nfr_enabled(request.config):
        return SeleniumUI(driver, timeout_s=timeout, locators=locators, downloads=downloads)

    from prodigyqa.nfr.probe import BiDiUnavailableError, SeleniumProbe

    try:
        probe = SeleniumProbe(driver)
    except BiDiUnavailableError as exc:
        pytest.fail(str(exc), pytrace=False)

    def on_visit(_driver: Any) -> None:
        _record_page(request, probe.collect())

    return SeleniumUI(
        driver, timeout_s=timeout, on_visit=on_visit, locators=locators, downloads=downloads
    )


_MCP_INSTALL_HINT = "The mcp_server fixture needs the mcp extra: pip install 'prodigyqa[mcp]'"


@pytest.fixture(scope="session")
def mcp_server(request: pytest.FixtureRequest) -> Iterator[MCPSession]:
    """A connected, synchronous MCP client for the server under test.

    The server comes from ``--qa-mcp``, the ``qa_mcp`` ini setting, or
    ``servers`` in ``[tool.prodigyqa.mcp]``; the first one wins. One connection
    serves the whole session. Testing more than one server? Open the others
    with :class:`~prodigyqa.mcp.MCPSession` yourself.

    .. code-block:: python

        def test_add(mcp_server):
            call = mcp_server.call("add", a=2, b=2)
            assert call.ok and call.structured == {"result": 4}
    """
    targets, cwd = mcp_targets(request.config)
    if not targets:
        pytest.fail(
            "The mcp_server fixture has no server. Pass --qa-mcp TARGET, or set servers "
            "in [tool.prodigyqa.mcp].",
            pytrace=False,
        )
    try:
        from prodigyqa.mcp import MCPConnectError, MCPSession
    except ImportError:  # pragma: no cover - the package imports mcp lazily
        pytest.fail(_MCP_INSTALL_HINT, pytrace=False)
    from prodigyqa.mcp.session import MissingDependencyError

    settings = request.config.stash.get(CONFIG_KEY, None) or Config()
    try:
        with MCPSession(targets[0], env=settings.mcp.env, cwd=cwd) as session:
            yield session
    except (MCPConnectError, MissingDependencyError) as exc:
        pytest.fail(str(exc), pytrace=False)

"""``prodigyqa check``: every NFR, plus your tests, in one command and one report.

.. code-block:: bash

    prodigyqa check https://staging.example.com/             # check a page
    prodigyqa check https://staging.example.com/ --crawl     # ...and the pages it links to
    prodigyqa check --tests tests/                           # run tests, check pages they open
    prodigyqa check https://example.com --tests tests/       # both, one report
    prodigyqa check --mcp "uv run python server.py"          # test an MCP server
    prodigyqa check --api http://localhost:8000/openapi.json # fuzz an API from its spec
    prodigyqa check --code                                   # check the project's own files
    prodigyqa check --compare golden.csv out.csv             # compare two data files
    prodigyqa check --tests tests/ --executor docker         # run it all in a container
    prodigyqa check                                          # nothing set up: same as --code
    prodigyqa mcp                                            # serve prodigyqa to a coding agent

Exit codes: 0 passed (or passed with warnings), 1 failed, 2 usage or setup
problem, 3 internal error. ``--json`` prints the results for scripts and agents.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from prodigyqa import __version__
from prodigyqa.config import Config, ConfigError, DataPair, load_config
from prodigyqa.report import write_report
from prodigyqa.results import CheckResult, Run, Status
from prodigyqa.visual.check import PageShots, not_set_up
from prodigyqa.visual.compare import VisualUnavailableError, require_visual

if TYPE_CHECKING:
    import pytest

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_INTERNAL = 0, 1, 2, 3

_VERDICT = {
    Status.PASSED: "passed",
    Status.WARNED: "passed with warnings",
    Status.FAILED: "failed",
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prodigyqa",
        description="Check performance, accessibility, security and reliability in one go.",
    )
    parser.add_argument("--version", action="version", version=f"prodigyqa {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    check = commands.add_parser(
        "check",
        help="Check pages and run tests, then write one report.",
        description="Check pages and run tests, then write one report.",
    )
    check.add_argument("urls", nargs="*", metavar="URL", help="Pages to check.")
    check.add_argument(
        "--tests",
        action="append",
        metavar="PATH",
        help="Run these tests too, checking every page the ui fixture opens. Repeatable.",
    )
    check.add_argument(
        "--crawl",
        action="store_true",
        help=(
            "Also check the pages each URL links to on the same site, then every link "
            "and the spelling. Limits and words go in [tool.prodigyqa.crawl]."
        ),
    )
    check.add_argument(
        "--mcp",
        action="append",
        metavar="TARGET",
        help="Test an MCP server: a URL (Streamable HTTP) or a command (stdio). Repeatable.",
    )
    check.add_argument(
        "--api",
        action="append",
        metavar="SPEC",
        help="Fuzz an API from its OpenAPI or GraphQL spec: a URL or a file. Repeatable.",
    )
    check.add_argument(
        "--code",
        nargs="?",
        const=".",
        metavar="DIR",
        help=(
            "Check the project's files with no app running: config, deploy files, migrations, "
            "environments, secrets and dependency vulnerabilities. DIR defaults to here. "
            "This is what plain 'prodigyqa check' does when nothing else is set up."
        ),
    )
    check.add_argument(
        "--compare",
        action="append",
        nargs=2,
        metavar=("EXPECTED", "ACTUAL"),
        help=(
            "Compare two data files (CSV, TSV, Excel, JSON, JSON Lines) and list every "
            "difference. Repeatable. Keys and tolerances go in [[tool.prodigyqa.data]]."
        ),
    )
    check.add_argument(
        "--update-contract",
        action="store_true",
        help="Approve the MCP servers' current tools, schemas and descriptions as the contract.",
    )
    check.add_argument(
        "--update-baselines",
        action="store_true",
        help="Approve how the pages look now as the visual baselines, instead of comparing.",
    )
    check.add_argument(
        "--profile", choices=("default", "release"), help="'release' fails on warnings."
    )
    check.add_argument("--report", metavar="DIR", help="Where to write the report.")
    check.add_argument(
        "--browser",
        default="chromium",
        choices=("chromium", "firefox", "webkit"),
        help="The Playwright browser that loads the URLs.",
    )
    check.add_argument(
        "--backend",
        choices=("playwright", "selenium"),
        help="Drive the browser with Playwright or Selenium. Defaults to backend in the "
        "config; Selenium's browser and Grid come from [tool.prodigyqa.selenium].",
    )
    check.add_argument(
        "--executor",
        metavar="NAME",
        help="Run the whole check somewhere else: 'local' (a new process), 'docker', or "
        "one a plugin adds. 'none' runs it here. Defaults to [tool.prodigyqa.executor].",
    )
    check.add_argument("--json", action="store_true", help="Print results.json to stdout.")
    serve = commands.add_parser(
        "mcp",
        help="Run prodigyqa as an MCP server (stdio) so a coding agent can run your tests.",
        description=(
            "Serve run_tests, check, list_failures and get_failure over MCP on stdio. "
            "Add it to your agent as: prodigyqa mcp"
        ),
    )
    serve.add_argument(
        "--project",
        metavar="DIR",
        type=Path,
        help="The project to work on. Defaults to the one around the current directory.",
    )
    return parser


def serve_mcp(args: argparse.Namespace) -> int:
    """Run ``prodigyqa mcp`` until the client disconnects."""
    from prodigyqa.mcp.session import require_sdk

    require_sdk()
    from prodigyqa.mcp.server import serve

    serve(args.project)
    return EXIT_OK


class _AddChecks:
    """Hands URL checks to the pytest session, so tests and pages share one run."""

    def __init__(self, checks: list[CheckResult]) -> None:
        self.checks = checks
        self.run: Run | None = None

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        from prodigyqa.plugin import RUN_KEY

        self.run = session.config.stash[RUN_KEY]
        self.run.add(*self.checks)


def _run_tests(
    paths: list[str],
    checks: list[CheckResult],
    profile: str,
    quiet: bool,
    extra: Sequence[str] = (),
) -> Run:
    import pytest

    bridge = _AddChecks(checks)
    # With --json, stdout carries only the JSON, so pytest's own output goes to stderr.
    with contextlib.redirect_stdout(sys.stderr) if quiet else contextlib.nullcontext():
        code = pytest.main(
            [*paths, "--qa-nfr", f"--qa-profile={profile}", *extra], plugins=[bridge]
        )
    if code == pytest.ExitCode.USAGE_ERROR:
        raise ConfigError("pytest could not start with those test paths; see its output above.")
    # INTERRUPTED includes collection errors, which the plugin records as errored checks.
    if bridge.run is None or code == pytest.ExitCode.INTERNAL_ERROR:
        msg = f"pytest stopped early (exit code {int(code)})."
        raise RuntimeError(msg)
    return bridge.run


def _compare(pairs: list[DataPair], base: Path) -> list[CheckResult]:
    if not pairs:
        return []
    from prodigyqa.data import check_data

    return check_data(pairs, base)


def _page_shots(config: Config, report: Path, *, update: bool) -> PageShots | None:
    """The visual check for URLs, once a team keeps baselines or approves the first ones."""
    if not update and not (config.base / config.visual.baselines).is_dir():
        return None
    if not update:
        require_visual()
    return PageShots(config.visual, config.base, report, update=update)


def _print_summary(run: Run, html: Path, out: TextIO) -> None:
    attention = [c for c in run.sorted_checks() if c.needs_action]
    out.write(f"prodigyqa: {_VERDICT[run.verdict]} | {len(run.checks)} checks")
    out.write(f" | {len(attention)} need attention\n" if attention else "\n")
    for check in attention:
        where = f" ({check.target})" if check.target and check.target != check.name else ""
        out.write(f"  {check.status.value.upper():8} {check.name}{where}: {check.message}\n")
    out.write(f"report: {html}\n")


def _forwarded(args: argparse.Namespace) -> list[str]:
    """The ``prodigyqa check`` arguments to hand to an executor, which runs them in place."""
    argv = [*args.urls]
    argv += [f"--tests={path}" for path in args.tests or []]
    argv += [f"--mcp={target}" for target in args.mcp or []]
    argv += [f"--api={spec}" for spec in args.api or []]
    for expected, actual in args.compare or []:
        argv += ["--compare", expected, actual]
    if args.code is not None:
        argv.append(f"--code={args.code}")
    argv += ["--crawl"] if args.crawl else []
    argv += ["--update-contract"] if args.update_contract else []
    argv += ["--update-baselines"] if args.update_baselines else []
    argv += [f"--profile={args.profile}"] if args.profile else []
    argv += [f"--backend={args.backend}"] if args.backend else []
    # The executor runs the check where it is, so it must not hand it on again.
    return [*argv, f"--browser={args.browser}", "--executor=none"]


def _check_elsewhere(
    args: argparse.Namespace, name: str, config: Config, report: str, out: TextIO, err: TextIO
) -> int:
    """Run the whole check through an executor and report what it brought back."""
    from prodigyqa.executor import Job, execute, get_executor

    settings = config.executor
    options = dict(settings.options) if name == settings.name else {}
    try:
        executor = get_executor(name, **options)
    except LookupError as exc:
        raise ConfigError(str(exc)) from exc
    job = Job("check", tuple(_forwarded(args)), Path.cwd(), Path(report), {}, settings.timeout_s)
    err.write(f"prodigyqa: running the check on the {executor.name} executor\n")
    outcome = execute(executor, job)
    if outcome.run is None:
        why = (
            f"it ran out of time after {settings.timeout_s:g} s"
            if outcome.timed_out
            else f"it stopped with exit code {outcome.exit_code} and wrote no results"
        )
        err.write(f"prodigyqa: the {executor.name} executor ran the check, but {why}.\n")
        if outcome.output.strip():
            err.write(f"Its last output:\n{outcome.output.rstrip()}\n")
        return EXIT_FAILED if outcome.timed_out else EXIT_USAGE
    run = outcome.run
    if args.json:
        out.write(run.to_json() + "\n")
    else:
        _print_summary(run, Path(report) / "report.html", out)
    return EXIT_FAILED if run.verdict is Status.FAILED else EXIT_OK


def check(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``prodigyqa check`` and return its exit code."""
    config = load_config()
    profile = args.profile or config.profile
    report = args.report or config.report
    executor = args.executor or config.executor.name
    if executor and executor != "none":
        return _check_elsewhere(args, executor, config, report, out, err)
    urls = list(args.urls or config.urls)
    tests = list(args.tests or [])
    servers = list(args.mcp or config.mcp.servers)
    specs = list(args.api or config.api.specs)
    typed_pairs = [DataPair(expected, actual) for expected, actual in args.compare or []]
    pairs = typed_pairs or list(config.data)
    # With nothing else to check, check the project itself: it always exists.
    code = args.code
    if code is None and not urls and not tests and not servers and not specs and not pairs:
        code = str(config.base)

    checks: list[CheckResult] = []
    if code is not None:
        from prodigyqa.code import check_code

        checks.extend(check_code(Path(code), config.code))
    shots = _page_shots(config, Path(report), update=args.update_baselines) if urls else None
    if urls:
        from prodigyqa.nfr.browse import check_urls

        crawl = config.crawl
        if args.crawl:
            crawl = dataclasses.replace(crawl, enabled=True)
        backend = args.backend or config.backend
        checks.extend(
            check_urls(
                urls,
                config.thresholds,
                browser=args.browser,
                crawl=crawl,
                base=config.base,
                selenium=config.selenium if backend == "selenium" else None,
                shots=shots,
            )
        )
    if servers and not tests:
        from prodigyqa.mcp.run import check_targets

        # Servers listed in the config run from the config file's directory.
        cwd = None if args.mcp else config.base
        checks.extend(check_targets(servers, config, update_contract=args.update_contract, cwd=cwd))
    if specs and not tests:
        from prodigyqa.api.run import check_apis

        # Spec files typed here are relative to where you are; ones in the config, to it.
        base = Path.cwd() if args.api else config.base
        checks.extend(check_apis(specs, config.api, config.thresholds, cwd=base))

    if tests:
        # The plugin checks the servers, so the mcp_server fixture in the tests uses them too.
        # Servers from the config are picked up by --qa-nfr; only pass the ones typed here.
        extra = [f"--qa-mcp={server}" for server in args.mcp or []]
        extra += [f"--qa-api={spec}" for spec in args.api or []]
        if args.update_contract:
            extra.append("--qa-update-contract")
        if args.backend:
            extra.append(f"--qa-backend={args.backend}")
        if args.update_baselines:
            extra.append("--qa-update-baselines")
        run = _run_tests(tests, checks, profile, quiet=args.json, extra=extra)
        # Pairs from the config are compared by the plugin, after the tests that write them.
        run.add(*_compare(typed_pairs, Path.cwd()))
    else:
        named = [*urls, *servers, *specs, *(f"{p.expected} vs {p.actual}" for p in pairs)]
        target = " ".join(named) or str(Path(code or ".").resolve())
        run = Run(target=target, profile=profile)
        base = Path.cwd() if typed_pairs else config.base
        unset = [not_set_up(run.target)] if urls and shots is None else []
        run.add(*checks, *_compare(pairs, base), *unset)
        run.finish()
    files = write_report(run, Path(report))

    if args.json:
        out.write(run.to_json() + "\n")
    else:
        _print_summary(run, files.html, out)
    return EXIT_FAILED if run.verdict is Status.FAILED else EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``prodigyqa`` command."""
    args = _parser().parse_args(argv)
    from prodigyqa.executor import ExecutorError
    from prodigyqa.mcp.scenarios import ScenarioError
    from prodigyqa.mcp.session import MissingDependencyError
    from prodigyqa.nfr.browse import BrowserUnavailableError

    try:
        if args.command == "mcp":
            return serve_mcp(args)
        return check(args, sys.stdout, sys.stderr)
    except (
        ConfigError,
        BrowserUnavailableError,
        ExecutorError,
        ScenarioError,
        MissingDependencyError,
        VisualUnavailableError,
    ) as exc:
        sys.stderr.write(f"prodigyqa: {exc}\n")
        return EXIT_USAGE
    except Exception as exc:  # noqa: BLE001 - last resort, with a clear message
        sys.stderr.write(f"prodigyqa: internal error: {type(exc).__name__}: {exc}\n")
        sys.stderr.write("Please report it with the command you ran.\n")
        return EXIT_INTERNAL


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

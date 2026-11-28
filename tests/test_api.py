"""API fuzzing: reading Schemathesis's reports, building its command, and real runs."""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server
from wsgiref.types import WSGIApplication

import pytest

from prodigyqa import cli
from prodigyqa.api import api_checks, check_apis, fuzz_spec, group_of, parse_junit
from prodigyqa.api.run import command, missing_variables, write_settings
from prodigyqa.config import APIConfig, ConfigError, load_config
from prodigyqa.executor import Ran
from prodigyqa.nfr.checks import Thresholds
from prodigyqa.results import CheckResult, Severity, Status
from tests.apis import shop

APIS = Path(__file__).parent / "apis"

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="schemathesis">
  <testcase name="GET /items/{item_id}">
    <failure type="failure" message="ST101, ST103">1. Test Case ID: oZ7JIZ

- ST101 Server error

- ST103 Undocumented status code

    Received: 500
    Documented: 200, 400, 404

[500] Internal Server Error:

    `{"error": "boom"}`

Reproduce with:

    curl -X GET http://localhost/items/null</failure>
    <failure type="failure" message="ST108">1. Test Case ID: yVyAvL

- ST108 Response violates schema

    "name" is a required property

[200] OK:

    `{"title": "no name"}`

Reproduce with:

    curl -X GET http://localhost/items/0</failure>
  </testcase>
  <testcase name="GET /slow">
    <failure type="failure" message="ST112">1. Test Case ID: abc

- ST112 Response time limit exceeded

    Actual: 2344.48ms
    Limit: 1000.00ms

Reproduce with:

    curl -X GET http://localhost/slow</failure>
  </testcase>
</testsuite></testsuites>
"""

REPORT = {
    "exit_code": 1,
    "operations": {"total": 2, "selected": 2, "tested": 2},
    "test_cases": {"generated": 27},
    "failures": [
        {"code": "ST101", "title": "Server error", "severity": "critical", "operations": ["A"]},
        {"code": "ST103", "title": "Undocumented status code", "severity": "medium"},
        {"code": "ST108", "title": "Response violates schema", "severity": "high"},
        {"code": "ST112", "title": "Response time limit exceeded", "severity": "low"},
    ],
    "warnings": {"missing_auth": [], "unmatched_filter": []},
}


def by_name(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {r.name: r for r in results}


def test_junit_gives_each_failure_its_detail_and_curl_line() -> None:
    failures, errors = parse_junit(JUNIT)
    assert errors == []
    assert [(f.code, f.operation) for f in failures] == [
        ("ST101", "GET /items/{item_id}"),
        ("ST103", "GET /items/{item_id}"),
        ("ST108", "GET /items/{item_id}"),
        ("ST112", "GET /slow"),
    ]
    assert failures[0].reproduce == "curl -X GET http://localhost/items/null"
    assert failures[0].detail == ""
    assert failures[1].detail == "Received: 500"
    assert failures[2].detail == '"name" is a required property'
    assert failures[2].case_id == "yVyAvL"


def test_a_server_traceback_shows_its_exception() -> None:
    text = JUNIT.replace(
        "- ST101 Server error\n",
        "- ST101 Server error\n\n    Traceback (most recent call last):\n"
        '      File "app.py", line 3\n    ValueError: bad id\n',
    )
    assert parse_junit(text)[0][0].detail == "ValueError: bad id"


def test_failures_group_into_four_checks_by_quality_attribute() -> None:
    assert group_of("ST101") == "api-server-errors"
    assert group_of("ST402") == "api-auth"
    assert group_of("ST112") == "api-latency"
    assert group_of("ST204") == "api-conformance"
    checks = by_name(api_checks("spec", REPORT, JUNIT))
    assert set(checks) == {"api-server-errors", "api-auth", "api-latency", "api-conformance"}
    errors = checks["api-server-errors"]
    assert errors.status is Status.FAILED
    assert errors.findings[0].severity is Severity.CRITICAL
    assert errors.findings[0].hint == "Reproduce with: curl -X GET http://localhost/items/null"
    assert errors.message == "1 problem(s) in 27 generated requests."
    assert errors.metrics == {"operations": 2.0, "cases": 27.0}
    conformance = checks["api-conformance"]
    assert conformance.status is Status.FAILED
    assert [f.rule for f in conformance.findings] == ["ST108", "ST103"]
    assert conformance.findings[0].message == (
        'Response violates schema: "name" is a required property'
    )
    latency = checks["api-latency"]
    assert (latency.status, latency.gate) == (Status.WARNED, False)
    assert checks["api-auth"].status is Status.PASSED


def test_moderate_findings_warn_and_ignored_codes_are_left_out() -> None:
    checks = by_name(api_checks("spec", REPORT, JUNIT, ignore=("ST108", "ST101")))
    assert checks["api-conformance"].status is Status.WARNED
    assert checks["api-server-errors"].status is Status.PASSED


def test_without_junit_the_json_summary_is_used() -> None:
    for junit in (None, "<not xml"):
        checks = by_name(api_checks("spec", REPORT, junit))
        assert [f.where for f in checks["api-server-errors"].findings] == ["A"]
        assert checks["api-conformance"].findings[0].hint == ""


def test_operations_that_refuse_every_request_ask_for_credentials() -> None:
    report = {**REPORT, "failures": [], "warnings": {"missing_auth": ["GET /secure"]}}
    auth = by_name(api_checks("spec", report))["api-auth"]
    assert auth.status is Status.WARNED
    assert "${API_TOKEN}" in auth.hint


def test_a_spec_that_wont_load_is_one_errored_check() -> None:
    dead = """<testsuites><testsuite><testcase name="Schema Loading Error">
    <error type="error">Connection failed

    Failed to establish a new connection: [Errno 111] Connection refused
    </error></testcase></testsuite></testsuites>"""
    report: dict[str, Any] = {"exit_code": 2, "operations": None, "failures": []}
    [result] = api_checks("http://x/openapi.json", report, dead, output="log line")
    assert (result.name, result.status) == ("api-fuzz", Status.ERRORED)
    assert result.message == (
        "Could not fuzz the API: Schema Loading Error: Connection failed: "
        "Failed to establish a new connection: [Errno 111] Connection refused"
    )
    assert result.evidence[0].data == "log line"
    [nothing] = api_checks("spec", None, output="first\nlast line")
    assert nothing.message == "Could not fuzz the API: last line"


def test_a_run_that_tested_nothing_says_so() -> None:
    report = {**REPORT, "exit_code": 2, "operations": {"total": 2, "selected": 0, "tested": 0}}
    [result] = api_checks("spec", report)
    assert (result.name, result.status) == ("api-fuzz", Status.ERRORED)
    assert 'methods = ["*"]' in result.hint


def test_the_example_api_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(Path(__file__).parents[1] / "examples" / "api")
    assert cli.main(["check", "--report", str(tmp_path)]) == cli.EXIT_OK


def test_operations_that_errored_warn_without_hiding_the_rest() -> None:
    junit = JUNIT.replace(
        '<testcase name="GET /slow">',
        '<testcase name="GET /secure"><error type="error">Runtime Error\n\nboom</error>'
        '</testcase><testcase name="GET /slow">',
    )
    checks = by_name(api_checks("spec", REPORT, junit))
    fuzz = checks["api-fuzz"]
    assert (fuzz.status, fuzz.gate) == (Status.WARNED, False)
    assert fuzz.message == "1 part(s) could not be fully tested: GET /secure: Runtime Error: boom"
    assert checks["api-server-errors"].status is Status.FAILED


def test_only_safe_methods_are_sent_and_secrets_stay_off_the_command_line(tmp_path: Path) -> None:
    settings = APIConfig(base_url="http://api", headers=(("Authorization", "Bearer ${TOKEN}"),))
    argv = command("spec.yaml", settings, Thresholds(api_response_ms=500), tmp_path, python="py")
    assert argv[:4] == ["py", "-m", "schemathesis.cli", "--no-color"]
    assert argv[argv.index("--include-method-regex") + 1] == "(?i)^(GET|HEAD|OPTIONS)$"
    assert argv[argv.index("--url") + 1] == "http://api"
    assert argv[argv.index("--max-response-time") + 1] == "0.5"
    assert "--continue-on-failure" in argv
    assert "--max-time" not in argv
    assert not any("Bearer" in part for part in argv)
    config_file = Path(argv[argv.index("--config-file") + 1])
    assert config_file.read_text(encoding="utf-8") == (
        'headers = { "Authorization" = "Bearer ${TOKEN}" }\n'
    )
    everything = APIConfig(app="shop:app", methods=("*",), max_time_s=30)
    argv = command("/openapi.json", everything, Thresholds(), tmp_path)
    assert "--include-method-regex" not in argv
    assert argv[argv.index("--app") + 1] == "shop:app"
    assert argv[argv.index("--max-time") + 1] == "30"
    assert write_settings((), tmp_path) is None


def test_missing_variables_are_found_before_the_run() -> None:
    headers = (("Authorization", "Bearer ${TOKEN}"), ("X-Key", "${KEY}-${TOKEN}"))
    assert missing_variables(headers, {"TOKEN": "t"}) == ["KEY"]
    [result] = fuzz_spec("http://x", APIConfig(headers=headers), Thresholds(), cwd=Path(), env={})
    assert result.status is Status.ERRORED
    assert result.message == "The headers use KEY, TOKEN, which your environment doesn't set."


def test_spec_files_need_to_exist_and_to_know_where_the_api_is(tmp_path: Path) -> None:
    [missing] = fuzz_spec("nope.yaml", APIConfig(), Thresholds(), cwd=tmp_path)
    assert "doesn't exist" in missing.message
    (tmp_path / "spec.yaml").write_text("openapi: 3.1.0\n", encoding="utf-8")
    [nowhere] = fuzz_spec("spec.yaml", APIConfig(), Thresholds(), cwd=tmp_path)
    assert "base_url" in nowhere.hint


def test_without_schemathesis_the_install_command_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("prodigyqa.api.run.importlib.util.find_spec", lambda name: None)
    [result] = fuzz_spec("http://x", APIConfig(), Thresholds(), cwd=Path())
    assert result.hint == "API fuzzing needs the api extra: pip install 'prodigyqa[api]'"


def test_api_config_is_read_and_checked(tmp_path: Path) -> None:
    (tmp_path / "prodigyqa.toml").write_text(
        '[api]\nspecs = ["openapi.yaml"]\nbase_url = "http://localhost:8000"\n'
        'methods = ["get", "post"]\nheaders = { Authorization = "Bearer ${T}" }\n'
        'examples = 10\nmax_time_s = 30\nignore = ["st103"]\n',
        encoding="utf-8",
    )
    api = load_config(tmp_path).api
    assert api.specs == ("openapi.yaml",)
    assert api.methods == ("GET", "POST")
    assert api.headers == (("Authorization", "Bearer ${T}"),)
    assert (api.examples, api.max_time_s, api.ignore) == (10, 30.0, ("ST103",))
    assert not api.all_methods
    assert APIConfig().methods == ("GET", "HEAD", "OPTIONS")
    for bad, message in [
        ("api = 1", "api must be a table"),
        ("[api]\nspec = 'x'", "unknown api key"),
        ("[api]\nheaders = { A = 1 }", "headers must be a table of strings"),
        ("[api]\nexamples = 0", "examples must be a whole number"),
        ("[api]\nmax_time_s = true", "max_time_s must be a number"),
    ]:
        (tmp_path / "prodigyqa.toml").write_text(bad + "\n", encoding="utf-8")
        with pytest.raises(ConfigError, match=message):
            load_config(tmp_path)


class _Quiet(WSGIRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


class _Threads(ThreadingMixIn, WSGIServer):
    daemon_threads = True


@contextlib.contextmanager
def serving(app: WSGIApplication) -> Iterator[str]:
    """Serve a WSGI app on a free port, so requests go over HTTP as they would in CI."""
    server = make_server("127.0.0.1", 0, app, server_class=_Threads, handler_class=_Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/openapi.json"
    finally:
        server.shutdown()
        server.server_close()


FAST = APIConfig(examples=10)
TOKEN = APIConfig(examples=10, headers=(("Authorization", "Bearer ${SHOP_TOKEN}"),))


def test_fuzzing_a_live_api_finds_its_bugs(tmp_path: Path) -> None:
    with serving(shop.buggy) as spec:
        checks = by_name(fuzz_spec(spec, FAST, Thresholds(), cwd=tmp_path))
    assert checks["api-server-errors"].status is Status.FAILED
    assert checks["api-auth"].status is Status.FAILED
    assert checks["api-conformance"].status is Status.FAILED
    server_error = checks["api-server-errors"].findings[0]
    assert server_error.where == "GET /items/{item_id}"
    assert server_error.hint.startswith("Reproduce with: curl -X GET")
    assert all(check.duration_s > 0 for check in checks.values())


def test_a_clean_api_passes_with_its_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHOP_TOKEN", "s3cret")
    with serving(shop.clean) as spec:
        checks = by_name(fuzz_spec(spec, TOKEN, Thresholds(), cwd=tmp_path))
    assert {name: c.status for name, c in checks.items()} == dict.fromkeys(checks, Status.PASSED)
    assert checks["api-auth"].metrics["operations"] == 2.0
    assert "s3cret" not in json.dumps([check.to_dict() for check in checks.values()])


def test_without_credentials_the_report_says_how_to_add_them(tmp_path: Path) -> None:
    with serving(shop.clean) as spec:
        auth = by_name(check_apis([spec], FAST, Thresholds(), cwd=tmp_path))["api-auth"]
    assert auth.status is Status.WARNED
    assert "[tool.prodigyqa.api] headers" in auth.hint


def test_prodigyqa_check_fuzzes_an_api_in_one_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prodigyqa.toml").write_text("[api]\nexamples = 10\n", encoding="utf-8")
    with serving(shop.buggy) as spec:
        code = cli.main(["check", "--api", spec])
    out = capsys.readouterr().out
    assert code == cli.EXIT_FAILED
    assert out.startswith("prodigyqa: failed")
    assert "api-server-errors" in out
    run = json.loads((tmp_path / "prodigyqa-report" / "results.json").read_text(encoding="utf-8"))
    assert {c["name"] for c in run["checks"]} >= {"api-server-errors", "api-conformance"}


def test_with_tests_the_api_is_fuzzed_in_the_same_run(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makepyfile(test_ok="def test_ok():\n    assert True\n")
    pytester.makefile(".toml", prodigyqa="[api]\nexamples = 10\n")
    monkeypatch.chdir(pytester.path)
    with serving(shop.buggy) as spec:
        code = cli.main(["check", "--tests", "test_ok.py", "--api", spec, "--json"])
    assert code == cli.EXIT_FAILED
    with serving(shop.clean) as spec:
        result = pytester.runpytest(f"--qa-api={spec}", "-p", "no:cacheprovider")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*prodigyqa: passed with warnings*"])


def test_an_app_can_be_fuzzed_in_process_without_a_server() -> None:
    settings = APIConfig(app="shop:buggy", examples=10)
    checks = by_name(fuzz_spec("/public.json", settings, Thresholds(), cwd=APIS))
    assert checks["api-server-errors"].status is Status.FAILED
    assert checks["api-conformance"].status is Status.FAILED


def test_an_api_that_is_down_is_reported_not_raised(tmp_path: Path) -> None:
    [result] = fuzz_spec("http://127.0.0.1:9/openapi.json", FAST, Thresholds(), cwd=tmp_path)
    assert result.status is Status.ERRORED
    assert "Connection failed" in result.message


def test_a_spec_file_is_read_against_base_url(tmp_path: Path) -> None:
    (tmp_path / "openapi.json").write_text(json.dumps(shop.PUBLIC), encoding="utf-8")
    with serving(shop.buggy) as spec:
        settings = APIConfig(base_url=spec.removesuffix("/openapi.json"), examples=10)
        checks = by_name(fuzz_spec("openapi.json", settings, Thresholds(), cwd=tmp_path))
    assert checks["api-server-errors"].status is Status.FAILED
    assert checks["api-server-errors"].target == str(tmp_path / "openapi.json")


@pytest.mark.parametrize(
    ("ran", "message"),
    [
        (Ran(None, "still going", timed_out=True), "Fuzzing was stopped after 600 s."),
        (Ran(2, "Error: no such option"), "Could not fuzz the API: Error: no such option"),
    ],
)
def test_runs_that_write_no_report_say_why(
    monkeypatch: pytest.MonkeyPatch, ran: Ran, message: str
) -> None:
    monkeypatch.setattr("prodigyqa.api.run.run_command", lambda *args, **kwargs: ran)
    [result] = fuzz_spec("http://x/openapi.json", FAST, Thresholds(), cwd=Path())
    assert result.status is Status.ERRORED
    assert result.message == message

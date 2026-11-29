from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar

import pytest

from prodigyqa import cli
from prodigyqa.nfr.browse import BrowserUnavailableError
from prodigyqa.results import Category, CheckResult, Status


def _png(colour: tuple[int, int, int] = (255, 255, 255)) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (4, 4), colour).save(out, format="PNG")
    return out.getvalue()


def _checks(status: Status) -> list[CheckResult]:
    return [
        CheckResult(
            "accessibility",
            Category.ACCESSIBILITY,
            status,
            target="https://a.example/",
            message="1 problem(s)" if status is not Status.PASSED else "fine",
        )
    ]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _fake_urls(
    monkeypatch: pytest.MonkeyPatch, status: Status, crawls: list[Any] | None = None
) -> list[Any]:
    seen: list[Any] = []

    def fake(
        urls: list[str],
        thresholds: Any,
        *,
        browser: str,
        crawl: Any = None,
        base: Any = None,
        selenium: Any = None,
        shots: Any = None,
    ) -> list[CheckResult]:
        seen.append((list(urls), browser if selenium is None else selenium))
        if shots is not None:
            return [*_checks(status), shots.check(urls[0], _png(), [])]
        if crawls is not None:
            crawls.append((crawl, base))
        return _checks(status)

    monkeypatch.setattr("prodigyqa.nfr.browse.check_urls", fake)
    return seen


def test_with_nothing_set_up_it_checks_the_project_files(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "settings.json").write_text('{"a": 1, "a": 2}', encoding="utf-8")
    assert cli.main(["check"]) == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "FAILED   config-files" in out
    assert "SKIPPED" not in out  # skipped checks don't need attention
    assert (project / "prodigyqa-report" / "results.json").is_file()


def test_code_runs_beside_other_checks_only_when_asked(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "settings.json").write_text("{", encoding="utf-8")
    _fake_urls(monkeypatch, Status.PASSED)
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_OK
    assert "config-files" not in capsys.readouterr().out
    assert cli.main(["check", "https://a.example/", "--code"]) == cli.EXIT_FAILED
    assert "config-files" in capsys.readouterr().out


def test_url_check_writes_one_report_and_prints_what_needs_attention(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _fake_urls(monkeypatch, Status.FAILED)
    assert cli.main(["check", "https://a.example/", "--browser", "firefox"]) == cli.EXIT_FAILED
    assert seen == [(["https://a.example/"], "firefox")]
    out = capsys.readouterr().out
    assert out.startswith("prodigyqa: failed")
    assert "FAILED   accessibility (https://a.example/): 1 problem(s)" in out
    assert (project / "prodigyqa-report" / "report.html").is_file()


def test_warnings_pass_by_default_and_fail_under_release(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_urls(monkeypatch, Status.WARNED)
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_OK
    assert cli.main(["check", "https://a.example/", "--profile", "release"]) == cli.EXIT_FAILED


def test_json_output_is_the_results_file(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_urls(monkeypatch, Status.PASSED)
    assert cli.main(["check", "https://a.example/", "--json", "--report", "out"]) == cli.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["verdict"] == "passed"
    assert {c["category"] for c in data["checks"]} >= {"accessibility", "visual"}
    assert (project / "out" / "results.json").is_file()


def test_urls_come_from_config(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "prodigyqa.toml").write_text('urls = ["https://from.config/"]\n')
    seen = _fake_urls(monkeypatch, Status.PASSED)
    assert cli.main(["check"]) == cli.EXIT_OK
    assert seen[0][0] == ["https://from.config/"]


def test_tests_and_urls_share_one_run(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_urls(monkeypatch, Status.PASSED)
    (project / "test_share.py").write_text("def test_ok():\n    pass\n")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright -p no:cacheprovider")
    assert cli.main(["check", "https://a.example/", "--tests", "test_share.py", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    names = {c["name"] for c in data["checks"]}
    assert {"test_share.py::test_ok", "accessibility", "visual"} <= names


def test_failing_tests_fail_the_command(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "test_bad.py").write_text("def test_bad():\n    assert False\n")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright -p no:cacheprovider")
    assert cli.main(["check", "--tests", "test_bad.py"]) == cli.EXIT_FAILED


def test_backend_flag_reaches_the_tests(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "test_backend.py").write_text(
        "def test_backend(request):\n"
        "    assert request.config.getoption('--qa-backend') == 'selenium'\n"
    )
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright -p no:cacheprovider")
    assert cli.main(["check", "--tests", "test_backend.py", "--backend", "selenium"]) == 0


def test_an_import_error_fails_instead_of_passing_empty(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue 12: a test file that can't be imported must fail the run, loudly."""
    (project / "test_broken_import.py").write_text("import not_a_real_module\n")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright -p no:cacheprovider")
    assert cli.main(["check", "--tests", "test_broken_import.py"]) == cli.EXIT_FAILED
    assert "ERRORED  test_broken_import.py" in capsys.readouterr().out


def test_bad_test_path_is_a_usage_error(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright -p no:cacheprovider")
    assert cli.main(["check", "--tests", "nope.py"]) == cli.EXIT_USAGE


def test_missing_browser_is_a_usage_error_with_the_fix(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake(*_a: Any, **_k: Any) -> list[CheckResult]:
        raise BrowserUnavailableError("playwright install chromium")

    monkeypatch.setattr("prodigyqa.nfr.browse.check_urls", fake)
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_USAGE
    assert "playwright install chromium" in capsys.readouterr().err


def test_internal_errors_are_reported_plainly(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake(*_a: Any, **_k: Any) -> list[CheckResult]:
        raise RuntimeError("kaput")

    monkeypatch.setattr("prodigyqa.nfr.browse.check_urls", fake)
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_INTERNAL
    assert "internal error: RuntimeError: kaput" in capsys.readouterr().err


def test_backend_flag_loads_urls_with_selenium(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "prodigyqa.toml").write_text('[selenium]\nbrowser = "edge"\n', encoding="utf-8")
    seen = _fake_urls(monkeypatch, Status.PASSED)
    assert cli.main(["check", "https://a.example/", "--backend", "selenium"]) == cli.EXIT_OK
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_OK
    assert seen[0][1].browser == "edge"
    assert seen[1][1] == "chromium"


def test_crawl_flag_turns_crawling_on(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    crawls: list[Any] = []
    _fake_urls(monkeypatch, Status.PASSED, crawls)
    assert cli.main(["check", "https://a.example/", "--crawl"]) == cli.EXIT_OK
    assert crawls[0][0].enabled
    assert crawls[0][0].max_pages == 25


def test_crawl_settings_come_from_the_config(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "pyproject.toml").write_text(
        '[tool.prodigyqa]\nurls = ["https://a.example/"]\n'
        '[tool.prodigyqa.crawl]\nmax_pages = 3\nwords = ["Acme"]\n'
    )
    crawls: list[Any] = []
    _fake_urls(monkeypatch, Status.PASSED, crawls)
    assert cli.main(["check"]) == cli.EXIT_OK
    settings, base = crawls[0]
    assert (settings.enabled, settings.max_pages, settings.words) == (True, 3, ("Acme",))
    assert base == project


def test_without_crawl_pages_are_checked_alone(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    crawls: list[Any] = []
    _fake_urls(monkeypatch, Status.PASSED, crawls)
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_OK
    assert not crawls[0][0].enabled


class _Boxed:
    """An executor that records the job and hands back what a real one would."""

    name = "boxed"
    jobs: ClassVar[list[Any]] = []
    outcome: ClassVar[Any] = None

    def __init__(self, **options: Any) -> None:
        self.options = options

    def start(self, job: Any) -> None:
        _Boxed.jobs.append((job, self.options))

    def run(self) -> int | None:
        return 0

    def collect(self) -> Any:
        return _Boxed.outcome

    def stop(self) -> None:
        pass


@pytest.fixture
def boxed(monkeypatch: pytest.MonkeyPatch) -> type[_Boxed]:
    from importlib.metadata import EntryPoint

    from prodigyqa import executor as executor_module

    _Boxed.jobs = []
    found = [EntryPoint("boxed", "tests.test_cli:_Boxed", executor_module.ENTRY_POINT_GROUP)]
    monkeypatch.setattr(executor_module, "entry_points", lambda group: found)
    return _Boxed


def test_the_executor_runs_the_whole_check_and_its_run_is_reported(
    project: Path, boxed: type[_Boxed], capsys: pytest.CaptureFixture[str]
) -> None:
    from prodigyqa.executor import Outcome
    from prodigyqa.results import Run

    (project / "prodigyqa.toml").write_text(
        '[executor]\nname = "boxed"\nimage = "shop:1"\ntimeout_s = 90\n'
    )
    run = Run(target="https://a.example/")
    run.add(*_checks(Status.FAILED))
    boxed.outcome = Outcome(run, exit_code=1)
    argv = ["check", "https://a.example/", "--tests", "tests", "--crawl", "--profile", "release"]
    assert cli.main([*argv, "--compare", "a.csv", "b.csv", "--report", "out"]) == cli.EXIT_FAILED
    job, options = boxed.jobs[0]
    assert options == {"image": "shop:1"}
    assert (job.kind, job.report_dir, job.cwd, job.timeout_s) == ("check", Path("out"), project, 90)
    assert job.args == (
        "https://a.example/", "--tests=tests", "--compare", "a.csv", "b.csv", "--crawl",
        "--profile=release", "--browser=chromium", "--executor=none",
    )  # fmt: skip
    captured = capsys.readouterr()
    assert "on the boxed executor" in captured.err
    assert "FAILED   accessibility (https://a.example/): 1 problem(s)" in captured.out
    assert f"report: {Path('out') / 'report.html'}" in captured.out


def test_none_runs_here_even_when_the_config_names_an_executor(
    project: Path, boxed: type[_Boxed]
) -> None:
    (project / "prodigyqa.toml").write_text('[executor]\nname = "boxed"\n')
    assert cli.main(["check", "--code", "--executor", "none"]) == cli.EXIT_OK
    assert boxed.jobs == []


def test_a_job_with_no_results_shows_why(
    project: Path, boxed: type[_Boxed], capsys: pytest.CaptureFixture[str]
) -> None:
    from prodigyqa.executor import Outcome

    boxed.outcome = Outcome(None, exit_code=125, output="Unable to find image\n")
    assert cli.main(["check", "--code", "--executor", "boxed"]) == cli.EXIT_USAGE
    err = capsys.readouterr().err
    assert "stopped with exit code 125 and wrote no results" in err
    assert "Unable to find image" in err
    boxed.outcome = Outcome(None, exit_code=None, timed_out=True)
    assert cli.main(["check", "--code", "--executor", "boxed", "--json"]) == cli.EXIT_FAILED
    assert "ran out of time after 1800 s" in capsys.readouterr().err


def test_an_unknown_executor_is_a_usage_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["check", "--executor", "kubernetes"]) == cli.EXIT_USAGE
    assert "Installed executors: docker, local" in capsys.readouterr().err
    assert cli.main(["check", "--executor", "docker"]) == cli.EXIT_USAGE  # no image


def test_the_local_executor_runs_the_check_in_a_new_process(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "settings.json").write_text('{"a": 1, "a": 2}', encoding="utf-8")
    assert cli.main(["check", "--code", "--executor", "local", "--json"]) == cli.EXIT_FAILED
    data = json.loads(capsys.readouterr().out)
    assert data["verdict"] == "failed"
    assert (project / "prodigyqa-report" / "report.html").is_file()


def test_urls_get_a_visual_check_once_baselines_are_approved(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_urls(monkeypatch, Status.PASSED)
    assert cli.main(["check", "https://a.example/", "--json"]) == cli.EXIT_OK
    visual = [c for c in json.loads(capsys.readouterr().out)["checks"] if c["name"] == "visual"]
    assert visual[0]["status"] == "skipped"
    assert "update-baselines" in visual[0]["hint"]

    assert cli.main(["check", "https://a.example/", "--update-baselines"]) == cli.EXIT_OK
    assert (project / "prodigyqa-baselines" / "a.example.png").is_file()
    capsys.readouterr()
    assert cli.main(["check", "https://a.example/", "--json"]) == cli.EXIT_OK
    visual = [c for c in json.loads(capsys.readouterr().out)["checks"] if c["name"] == "visual"]
    assert visual == [visual[0]]
    assert (visual[0]["status"], visual[0]["target"]) == ("passed", "https://a.example/")


def test_update_baselines_reaches_the_tests(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (project / "test_update.py").write_text(
        "def test_update(request):\n    assert request.config.getoption('--qa-update-baselines')\n"
    )
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:playwright -p no:cacheprovider")
    assert cli.main(["check", "--tests", "test_update.py", "--update-baselines"]) == 0

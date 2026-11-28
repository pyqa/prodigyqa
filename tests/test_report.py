from pathlib import Path
from xml.etree import ElementTree as ET

from prodigyqa.report import render_html, render_junit, write_report
from prodigyqa.results import Category, CheckResult, Evidence, Finding, Run, Severity, Status


def sample_run() -> Run:
    return Run(
        target="https://example.com",
        checks=[
            CheckResult(
                name="accessibility",
                category=Category.ACCESSIBILITY,
                status=Status.FAILED,
                target="https://example.com",
                message="1 serious violation",
                hint="Fix the colour contrast of the hero text.",
                findings=[
                    Finding(
                        "color-contrast",
                        "Text contrast is 2.1:1",
                        Severity.SERIOUS,
                        where="#hero > p",
                        help_url="https://dequeuniversity.com/rules/axe/4.11/color-contrast",
                    )
                ],
                evidence=[Evidence("screenshot", "page", path="shots/page.png")],
            ),
            CheckResult(
                name="security",
                category=Category.SECURITY,
                status=Status.WARNED,
                message="No Content-Security-Policy",
                gate=False,
            ),
            CheckResult(name="test_home", category=Category.FUNCTIONAL, status=Status.PASSED),
            CheckResult(
                name="visual",
                category=Category.VISUAL,
                status=Status.SKIPPED,
                message="planned for 2.0 beta",
            ),
        ],
    )


def test_html_opens_on_what_needs_action() -> None:
    html = render_html(sample_run())
    attention = html.index("Needs your attention (2)")
    everything_else = html.index("Everything else (2)")
    assert attention < html.index("color-contrast") < everything_else
    assert html.index("test_home") > everything_else
    assert "Fix the colour contrast" in html


def test_html_shows_status_in_words_not_only_colour() -> None:
    html = render_html(sample_run())
    assert "<p>Failed</p>" in html
    assert ">Warning<" in html
    assert ">Skipped<" in html


def test_html_is_self_contained_and_escapes_input() -> None:
    run = Run(
        checks=[
            CheckResult(
                name="<script>alert(1)</script>",
                category=Category.FUNCTIONAL,
                status=Status.FAILED,
                findings=[Finding("r", "m", help_url="javascript:alert(1)")],
                evidence=[Evidence("file", "secret", path="../../etc/passwd")],
            )
        ]
    )
    html = render_html(run)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "javascript:" not in html
    assert "etc/passwd" not in html
    assert "<link" not in html
    assert "http-equiv='Content-Security-Policy'" in html


def test_html_for_a_clean_run() -> None:
    html = render_html(Run(checks=[CheckResult("t", Category.FUNCTIONAL, Status.PASSED)]))
    assert "Nothing. Every check passed." in html


def test_junit_maps_statuses() -> None:
    root = ET.fromstring(render_junit(sample_run()))  # noqa: S314 - XML we just generated
    cases = {case.get("name"): case for case in root.iter("testcase")}
    assert cases["accessibility [https://example.com]"].find("failure") is not None
    assert cases["visual"].find("skipped") is not None
    warned = cases["security"].find("system-out")
    assert warned is not None
    assert warned.text is not None
    assert warned.text.startswith("WARNING")
    assert root.get("tests") == "4"


def test_write_report_writes_three_files(tmp_path: Path) -> None:
    files = write_report(sample_run(), tmp_path / "out")
    assert files.html.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert Run.load(files.json).verdict is Status.FAILED
    assert files.junit.exists()

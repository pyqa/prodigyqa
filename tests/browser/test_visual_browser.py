"""The visual check in a real browser: approve a page, compare it again, catch a change."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from prodigyqa.config import VisualConfig
from prodigyqa.nfr.browse import check_urls
from prodigyqa.results import Status
from prodigyqa.visual import PageShots, url_name
from tests.browser.conftest import BROWSERS_PATH


def _visual(url: str, shots: PageShots) -> Status:
    return next(c for c in check_urls([url], shots=shots) if c.name == "visual").status


def test_an_approved_page_passes_and_a_changed_one_fails(tmp_path: Path, site_url: str) -> None:
    home, about = f"{site_url}/index.html", f"{site_url}/about.html"
    settings = VisualConfig(mask=("#no-such-element",))
    assert _visual(home, PageShots(settings, tmp_path, update=True)) is Status.PASSED
    compare = PageShots(settings, tmp_path, report_dir=tmp_path / "report")
    assert _visual(home, compare) is Status.PASSED
    assert _visual(about, compare) is Status.WARNED  # no baseline for it yet

    # Hold the about page to the home page's baseline: it looks different.
    baselines = tmp_path / "prodigyqa-baselines"
    shutil.copy(baselines / f"{url_name(home)}.png", baselines / f"{url_name(about)}.png")
    [changed] = [c for c in check_urls([about], shots=compare) if c.name == "visual"]
    assert changed.status is Status.FAILED
    assert (tmp_path / "report" / f"visual/{url_name(about)}.changes.png").is_file()


def test_the_visual_fixture_with_a_real_page(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, site_url: str
) -> None:
    monkeypatch.delenv("PYTEST_ADDOPTS")  # a subprocess run can load pytest-playwright
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", BROWSERS_PATH)
    monkeypatch.setenv("SITE_URL", site_url)
    pytester.makepyfile(
        """
        import os

        def test_home(ui, visual):
            ui.open(os.environ["SITE_URL"] + "/index.html")
            visual.check("home", mask=["h1"])
        """
    )
    approve = pytester.runpytest_subprocess("--qa-update-baselines")
    assert approve.ret == pytest.ExitCode.OK
    assert (pytester.path / "prodigyqa-baselines" / "home.png").is_file()
    again = pytester.runpytest_subprocess("--qa-report=out")
    assert again.ret == pytest.ExitCode.OK
    data = json.loads(Path(pytester.path, "out", "results.json").read_text("utf-8"))
    assert [c["status"] for c in data["checks"] if c["name"] == "visual"] == ["passed"]

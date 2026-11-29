"""The visual check: comparing images, approving baselines, and the visual fixture."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from prodigyqa import cli
from prodigyqa.config import ConfigError, VisualConfig, load_config
from prodigyqa.results import Category, Status
from prodigyqa.visual import (
    Comparer,
    Diff,
    PageShots,
    PixelmatchComparer,
    VisualUnavailableError,
    check_image,
    compare_images,
    not_set_up,
    slug,
    url_name,
)
from prodigyqa.visual.check import boxes
from prodigyqa.visual.compare import read_image, require_visual

WHITE = (255, 255, 255)


def png(
    size: tuple[int, int] = (10, 10), *, dots: dict[tuple[int, int], Any] | None = None
) -> bytes:
    image = Image.new("RGB", size, WHITE)
    for xy, colour in (dots or {}).items():
        image.putpixel(xy, colour)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_the_same_image_has_no_changes() -> None:
    diff = compare_images(png(), png())
    assert (diff.changed, diff.ratio, diff.box, diff.image) == (0, 0.0, None, None)
    assert not diff.size_changed


def test_changed_pixels_are_counted_boxed_and_drawn_in_red() -> None:
    diff = compare_images(png(), png(dots={(2, 3): (0, 0, 0), (7, 8): (0, 0, 0)}))
    assert diff.changed == 2
    assert diff.ratio == pytest.approx(0.02)
    assert diff.box == (2, 3, 8, 9)
    assert diff.image is not None
    drawn = Image.open(io.BytesIO(diff.image)).convert("RGB")
    assert drawn.getpixel((2, 3)) == (230, 0, 0)
    assert drawn.getpixel((0, 0)) != (230, 0, 0)


def test_small_colour_moves_stay_under_the_threshold() -> None:
    nearly_white = png(dots={(1, 1): (250, 250, 250)})
    assert compare_images(png(), nearly_white).changed == 0
    assert compare_images(png(), nearly_white, threshold=0).changed == 1


def _edge(shade: int) -> bytes:
    """A black square on white whose left edge is one column of grey."""
    dots = {(x, y): (0, 0, 0) for x in range(4, 8) for y in range(2, 8)}
    dots.update({(3, y): (shade, shade, shade) for y in range(2, 8)})
    return png(dots=dots)


def test_anti_aliasing_is_not_a_change_but_is_drawn() -> None:
    diff = compare_images(_edge(90), _edge(200))  # the edge rendered a little softer
    assert (diff.changed, diff.antialiased) == (0, 6)
    moved = compare_images(_edge(90), png(dots={(5, 5): (0, 0, 0)}))
    assert moved.changed > 0
    assert moved.image is not None
    drawn = Image.open(io.BytesIO(moved.image)).convert("RGB")
    assert drawn.getpixel((5, 2)) == (230, 0, 0)


def test_colour_changes_weigh_like_eyes_see_them() -> None:
    darker = compare_images(png(), png(dots={(1, 1): (200, 200, 200)}))
    tinted = compare_images(png(), png(dots={(1, 1): (255, 255, 200)}))
    assert (darker.changed, tinted.changed) == (1, 0)  # yellow on white is hard to see


def test_masked_boxes_are_left_out() -> None:
    clock = png(dots={(5, 5): (0, 0, 0)})
    assert compare_images(png(), clock, masks=[(4, 4, 6, 6)]).changed == 0


def test_a_different_size_counts_as_all_changed() -> None:
    diff = compare_images(png((10, 10)), png((10, 12)))
    assert diff.size_changed
    assert diff.ratio == 1.0
    assert (diff.expected_size, diff.actual_size) == ((10, 10), (10, 12))


def test_transparency_compares_as_white(tmp_path: Path) -> None:
    clear = io.BytesIO()
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(clear, format="PNG")
    assert compare_images(png(), clear.getvalue()).changed == 0


def test_files_of_other_formats_are_read(tmp_path: Path) -> None:
    Image.new("RGB", (10, 10), WHITE).save(tmp_path / "a.bmp")
    (tmp_path / "b.png").write_bytes(png())
    assert compare_images(tmp_path / "a.bmp", str(tmp_path / "b.png")).changed == 0
    assert read_image(tmp_path / "b.png") == png()


def test_another_comparer_can_take_over() -> None:
    class Always:
        name = "always"

        def compare(self, expected: bytes, actual: bytes, **_: Any) -> Diff:
            return Diff((1, 1), (1, 1), changed=1)

    assert isinstance(PixelmatchComparer(), Comparer)
    assert compare_images(png(), png(), comparer=Always()).changed == 1


def test_names_become_file_names() -> None:
    assert slug("Checkout / step 2") == "checkout-step-2"
    assert slug("///") == "page"
    assert url_name("https://Shop.example/cart/?q=1#top") == "shop.example-cart"
    assert url_name("http://shop.example/") == "shop.example"
    assert boxes([[1.4, 2.6, 3, 4]]) == ((1, 3, 3, 4),)
    assert boxes(None) == ()


def _check(tmp_path: Path, image: bytes, **kwargs: Any) -> Any:
    return check_image(
        "Home", image, VisualConfig(), base=tmp_path, report_dir=tmp_path / "report", **kwargs
    )


def test_approving_then_comparing(tmp_path: Path) -> None:
    approved = _check(tmp_path, png(), update=True)
    assert approved.status is Status.PASSED
    assert "Approved" in approved.message
    assert (tmp_path / "prodigyqa-baselines" / "home.png").read_bytes() == png()

    same = _check(tmp_path, png())
    assert same.status is Status.PASSED
    assert same.category is Category.VISUAL
    assert same.metrics == {"changed_pixels": 0, "changed_ratio": 0.0}
    assert same.evidence == []


def test_a_drifted_page_fails_and_shows_all_three_images(tmp_path: Path) -> None:
    _check(tmp_path, png(), update=True)
    result = _check(tmp_path, png(dots={(0, 0): (0, 0, 0)}))
    assert result.status is Status.FAILED
    assert result.message == "1.00% of the page changed, within (0, 0, 1, 1); up to 0.10% may."
    assert "--update-baselines" in result.hint
    assert [e.name for e in result.evidence] == ["expected", "actual", "changes"]
    assert all((tmp_path / "report" / e.path).is_file() for e in result.evidence if e.path)
    assert result.evidence[0].path == "visual/home.expected.png"


def test_a_small_drift_within_the_tolerance_passes(tmp_path: Path) -> None:
    _check(tmp_path, png((100, 100)), update=True)
    loose = check_image("Home", png((100, 100), dots={(0, 0): (0, 0, 0)}),
                        VisualConfig(tolerance=0.01), base=tmp_path)  # fmt: skip
    assert loose.status is Status.PASSED
    strict = VisualConfig(tolerance=0)
    check_image("Wide", png((100, 200)), strict, base=tmp_path, update=True)
    tiny = check_image("Wide", png((100, 200), dots={(0, 0): (0, 0, 0)}), strict, base=tmp_path)
    assert tiny.message.startswith("1 pixel(s) of the page changed")


def test_a_resized_page_says_both_sizes(tmp_path: Path) -> None:
    _check(tmp_path, png(), update=True)
    result = _check(tmp_path, png((12, 10)))
    assert result.status is Status.FAILED
    assert result.message == "The page is 12x10 pixels now; the baseline is 10x10."
    assert "docker executor" in result.hint
    assert [e.name for e in result.evidence] == ["expected", "actual"]


def test_no_baseline_yet_keeps_the_screenshot_to_look_at(tmp_path: Path) -> None:
    result = _check(tmp_path, png())
    assert result.status is Status.FAILED
    assert result.message == "No approved baseline prodigyqa-baselines/home.png yet."
    assert result.hint.startswith("Look at the new screenshot in the report. If it is right,")
    assert [e.name for e in result.evidence] == ["actual"]
    quiet = check_image("Home", png(), VisualConfig(), base=tmp_path, missing=Status.WARNED)
    assert quiet.status is Status.WARNED
    assert quiet.evidence == []  # no report directory, nothing written


def test_pages_by_url_warn_without_a_baseline(tmp_path: Path) -> None:
    shots = PageShots(VisualConfig(), tmp_path)
    result = shots.check("https://shop.example/cart?token=abc", png(), [[0, 0, 1, 1]])
    assert result.status is Status.WARNED
    assert result.target == "https://shop.example/cart"
    broken = shots.failed("https://shop.example/", "Target closed\nstack")
    assert broken.status is Status.ERRORED
    assert broken.message == "The screenshot couldn't be taken: Target closed"
    assert shots.failed("https://a/", "").message.endswith("no reason given")


def test_not_set_up_is_named_not_hidden() -> None:
    result = not_set_up("site")
    assert (result.category, result.status, result.gate) == (Category.VISUAL, Status.SKIPPED, False)


@pytest.mark.parametrize("module", ["PIL", "numpy"])
def test_without_pillow_or_numpy_the_fix_is_named(
    monkeypatch: pytest.MonkeyPatch, module: str
) -> None:
    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(VisualUnavailableError, match=r"prodigyqa\[visual\]"):
        require_visual()


def test_the_visual_table(tmp_path: Path) -> None:
    (tmp_path / "prodigyqa.toml").write_text(
        '[visual]\nbaselines = "shots"\ntolerance = 0.01\nthreshold = 0\nmask = "#clock"\n'
    )
    assert load_config(tmp_path).visual == VisualConfig("shots", 0.01, 0.0, ("#clock",))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("visual = 1", "visual must be a table"),
        ("[visual]\nbaseline = 'x'", "unknown visual key"),
        ("[visual]\nbaselines = ''", "visual.baselines must be"),
        ("[visual]\ntolerance = 5", "share from 0 to 1"),
    ],
)
def test_visual_mistakes(tmp_path: Path, text: str, message: str) -> None:
    (tmp_path / "prodigyqa.toml").write_text(text)
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)


def test_the_cli_says_how_to_install_pillow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prodigyqa-baselines").mkdir()
    monkeypatch.setitem(sys.modules, "PIL", None)
    assert cli.main(["check", "https://a.example/"]) == cli.EXIT_USAGE
    assert "prodigyqa[visual]" in capsys.readouterr().err


class FakeUI:
    """Stands in for the ui fixture: a Playwright-like page or a Selenium-like driver."""

    def __init__(self, image: bytes, selenium: bool) -> None:
        self.page: Any = _Driver(image) if selenium else _Page(image)


class _Page:
    def __init__(self, image: bytes) -> None:
        self.image = image
        self.selectors: list[str] = []

    def evaluate(self, script: str, selectors: list[str]) -> list[list[int]]:
        assert "devicePixelRatio" in script
        self.selectors = selectors
        return [[0, 0, 1, 1]]

    def screenshot(self) -> bytes:
        return self.image


class _Driver(_Page):
    def execute_script(self, script: str, selectors: list[str]) -> list[list[int]]:
        assert script.startswith("return (")
        return self.evaluate(script, selectors)

    def get_screenshot_as_png(self) -> bytes:
        return self.image


VISUAL_TESTS = """
import io, pytest
from PIL import Image
from test_visual import FakeUI, png

@pytest.fixture
def ui(request):
    dot = {(5, 5): (0, 0, 0)} if request.config.getoption("--changed") else {}
    return FakeUI(png(dots=dot), selenium=request.config.getoption("--sel"))

def test_page(ui, visual):
    visual.check("home", mask=["#ad"])
    assert ui.page.selectors == ["#clock", "#ad"]

def test_logo(visual, tmp_path):
    result = visual.check("logo", png())
    assert result.status.value == "passed"
"""


@pytest.fixture
def visual_project(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.syspathinsert(Path(__file__).parent)
    pytester.makeconftest(
        "def pytest_addoption(parser):\n"
        "    parser.addoption('--changed', action='store_true')\n"
        "    parser.addoption('--sel', action='store_true')\n"
    )
    pytester.makefile(".toml", prodigyqa='[visual]\nmask = ["#clock"]\n')
    pytester.makepyfile(test_shop=VISUAL_TESTS)
    return pytester


@pytest.mark.parametrize("selenium", [False, True])
def test_the_visual_fixture_from_first_run_to_drift(
    visual_project: pytest.Pytester, selenium: bool
) -> None:
    flags = ["-p", "no:playwright", "--qa-report=out", *(["--sel"] if selenium else [])]
    first = visual_project.runpytest(*flags)
    first.assert_outcomes(failed=2)
    assert "No approved baseline prodigyqa-baselines/home.png yet" in first.stdout.str()

    visual_project.runpytest(*flags, "--qa-update-baselines").assert_outcomes(passed=2)
    assert (visual_project.path / "prodigyqa-baselines" / "home.png").is_file()
    visual_project.runpytest(*flags).assert_outcomes(passed=2)

    drifted = visual_project.runpytest(*flags, "--changed")
    drifted.assert_outcomes(passed=1, failed=1)
    data = json.loads((visual_project.path / "out" / "results.json").read_text("utf-8"))
    home = next(c for c in data["checks"] if c["name"] == "visual" and c["target"] == "home")
    assert home["status"] == "failed"
    assert (visual_project.path / "out" / "visual" / "home.changes.png").is_file()


def test_nfr_runs_name_the_visual_check_until_it_is_used(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_ok(): pass")
    pytester.runpytest("-p", "no:playwright", "--qa-nfr", "--qa-report=out")
    data = json.loads((pytester.path / "out" / "results.json").read_text("utf-8"))
    visual = [c for c in data["checks"] if c["category"] == "visual"]
    assert [(c["status"], c["name"]) for c in visual] == [("skipped", "visual")]

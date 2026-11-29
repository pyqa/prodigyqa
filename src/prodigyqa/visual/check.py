"""The visual check: does a page still look like its approved baseline?

A baseline is a PNG in the baselines directory (``prodigyqa-baselines`` by
default), committed with the code. ``--update-baselines`` approves how pages
look now. When a page drifts past the tolerance, the check fails and the report
shows the baseline, the new screenshot and the changes in red side by side.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from prodigyqa.results import Category, CheckResult, Evidence, Status
from prodigyqa.visual.compare import Box, Comparer, compare_images

if TYPE_CHECKING:
    from prodigyqa.config import VisualConfig

NAME = "visual"
_EVIDENCE_DIR = "visual"

_APPROVE = (
    "approve it with 'prodigyqa check --update-baselines' "
    "(or 'pytest --qa-update-baselines') and commit the baselines directory."
)
APPROVE_HINT = "If the change is intended, " + _APPROVE

CAPTURE_JS = """
(selectors) => {
  const calm = document.createElement('style');
  calm.textContent = '*, *::before, *::after { animation: none !important; '
    + 'transition: none !important; caret-color: transparent !important; }';
  (document.head || document.documentElement).appendChild(calm);
  const ratio = window.devicePixelRatio || 1;
  const boxes = [];
  for (const selector of selectors) {
    let found = [];
    try { found = document.querySelectorAll(selector); } catch (e) { continue; }
    for (const element of found) {
      const r = element.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        boxes.push([r.left * ratio, r.top * ratio, r.right * ratio, r.bottom * ratio]);
      }
    }
  }
  return boxes;
}
"""
"""Stops animations and the text cursor, and returns the boxes to leave out, in pixels."""


def slug(name: str) -> str:
    """A file name for a baseline: ``"Checkout / step 2"`` becomes ``"checkout-step-2"``."""
    cleaned = re.sub(r"[^a-z0-9._]+", "-", name.lower()).strip("-.")
    return cleaned or "page"


def url_name(url: str) -> str:
    """The baseline name for a page: its host and path, like ``"shop.example-cart"``."""
    without_scheme = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url.lower()).split("#")[0]
    return slug(without_scheme.split("?")[0].rstrip("/"))


def boxes(raw: Any) -> tuple[Box, ...]:
    """The mask boxes the capture script returned, as whole pixels."""
    found: list[Box] = []
    for item in raw or []:
        left, top, right, bottom = (round(float(v)) for v in item)
        found.append((left, top, right, bottom))
    return tuple(found)


def not_set_up(target: str) -> CheckResult:
    """Say plainly that no page has an approved look yet, rather than leave the check out."""
    return CheckResult(
        NAME,
        Category.VISUAL,
        Status.SKIPPED,
        target=target,
        gate=False,
        message="No approved baselines yet, so nothing was compared.",
        hint=(
            "Approve how the pages look now with 'prodigyqa check URL --update-baselines' "
            "or 'pytest --qa-update-baselines', then commit the baselines directory."
        ),
    )


def check_image(
    name: str,
    png: bytes,
    settings: VisualConfig,
    *,
    base: Path,
    report_dir: Path | None = None,
    update: bool = False,
    target: str | None = None,
    masks: Sequence[Box] = (),
    missing: Status = Status.FAILED,
    comparer: Comparer | None = None,
) -> CheckResult:
    """Compare ``png`` with the approved baseline called ``name``.

    Args:
        name: The baseline's name; it becomes the file name.
        png: The new screenshot.
        settings: ``[tool.prodigyqa.visual]``: where baselines live and how
            much change to allow.
        base: The directory ``settings.baselines`` is relative to.
        report_dir: Where to put the images the report shows, or ``None``.
        update: Approve ``png`` as the baseline instead of comparing.
        target: What the result is about; defaults to ``name``.
        masks: Boxes to leave out, such as a clock or an ad.
        missing: The status when there is no baseline yet.
        comparer: Another :class:`~prodigyqa.visual.compare.Comparer`.
    """
    file_name = f"{slug(name)}.png"
    baseline = base / settings.baselines / file_name
    result = CheckResult(NAME, Category.VISUAL, Status.PASSED, target=target or name)

    def keep(label: str, data: bytes) -> None:
        if report_dir is None:
            return
        relative = f"{_EVIDENCE_DIR}/{slug(name)}.{label}.png"
        (report_dir / _EVIDENCE_DIR).mkdir(parents=True, exist_ok=True)
        (report_dir / relative).write_bytes(data)
        result.evidence.append(Evidence("screenshot", label, path=relative))

    if update:
        baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline.write_bytes(png)
        result.message = f"Approved as the baseline {settings.baselines}/{file_name}."
        return result
    if not baseline.is_file():
        result.status = missing
        result.message = f"No approved baseline {settings.baselines}/{file_name} yet."
        result.hint = "Look at the new screenshot in the report. If it is right, " + _APPROVE
        keep("actual", png)
        return result

    expected = baseline.read_bytes()
    diff = compare_images(
        expected, png, threshold=settings.threshold, masks=masks, comparer=comparer
    )
    result.metrics = {"changed_pixels": diff.changed, "changed_ratio": round(diff.ratio, 6)}
    if diff.size_changed:
        (w0, h0), (w1, h1) = diff.expected_size, diff.actual_size
        result.status = Status.FAILED
        result.message = f"The page is {w1}x{h1} pixels now; the baseline is {w0}x{h0}."
        result.hint = (
            "Screenshots must come from the same window size and screen. Run the check "
            "where the baseline was made, such as with the docker executor. " + APPROVE_HINT
        )
    elif diff.ratio > settings.tolerance:
        result.status = Status.FAILED
        share = f"{diff.ratio:.2%}" if diff.ratio >= 0.0001 else f"{diff.changed} pixel(s)"
        where = f", within {diff.box}" if diff.box else ""
        result.message = f"{share} of the page changed{where}; up to {settings.tolerance:.2%} may."
        result.hint = APPROVE_HINT
    else:
        result.message = "Looks like the approved baseline."
        return result
    keep("expected", expected)
    keep("actual", png)
    if diff.image is not None:
        keep("changes", diff.image)
    return result


@dataclass(frozen=True)
class PageShots:
    """The visual check for pages checked by URL: one baseline per page, named by its URL.

    A page with no baseline warns, since the team keeps baselines but not for it.
    """

    settings: VisualConfig
    base: Path
    report_dir: Path | None = None
    update: bool = False

    def check(self, url: str, png: bytes, raw_boxes: Any = ()) -> CheckResult:
        """Hold one page's screenshot to its baseline. ``raw_boxes`` come from CAPTURE_JS."""
        from prodigyqa.nfr.visit import redact_url

        return check_image(
            url_name(url),
            png,
            self.settings,
            base=self.base,
            report_dir=self.report_dir,
            update=self.update,
            target=redact_url(url),
            masks=boxes(raw_boxes),
            missing=Status.WARNED,
        )

    def failed(self, url: str, error: str) -> CheckResult:
        """The page loaded, but its screenshot couldn't be taken."""
        from prodigyqa.nfr.visit import redact_url

        first = error.strip().splitlines()[0] if error.strip() else "no reason given"
        return CheckResult(
            NAME,
            Category.VISUAL,
            Status.ERRORED,
            target=redact_url(url),
            message=f"The screenshot couldn't be taken: {first}",
        )

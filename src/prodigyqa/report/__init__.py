"""Write a run to disk as ``report.html``, ``results.json`` and ``junit.xml``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from prodigyqa.report.html import render_html
from prodigyqa.report.junit import render_junit
from prodigyqa.results import Run

__all__ = ["ReportFiles", "render_html", "render_junit", "write_report"]


@dataclass(frozen=True, slots=True)
class ReportFiles:
    """Where each output of :func:`write_report` landed."""

    directory: Path
    html: Path
    json: Path
    junit: Path


def write_report(run: Run, directory: str | Path) -> ReportFiles:
    """Write all three outputs for ``run`` into ``directory``, creating it if needed.

    The HTML report is one self-contained file that works offline, so it can be
    attached to a CI run or emailed. ``results.json`` is the machine-readable
    copy for agents and tools, and ``junit.xml`` feeds CI test summaries.
    """
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    files = ReportFiles(
        directory=out,
        html=out / "report.html",
        json=out / "results.json",
        junit=out / "junit.xml",
    )
    files.json.write_text(run.to_json(), encoding="utf-8")
    files.junit.write_text(render_junit(run), encoding="utf-8")
    files.html.write_text(render_html(run), encoding="utf-8")
    return files

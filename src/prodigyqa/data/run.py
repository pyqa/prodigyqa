"""Run the data comparisons listed in the config, each as one check."""

from __future__ import annotations

import time
from collections.abc import Iterable
from pathlib import Path

from prodigyqa.config import DataPair
from prodigyqa.data.compare import compare
from prodigyqa.data.load import DataFileError
from prodigyqa.results import Category, CheckResult, Status


def _resolve(base: Path, name: str) -> Path:
    path = Path(name)
    return path if path.is_absolute() else base / path


def check_pair(pair: DataPair, base: Path) -> CheckResult:
    """Compare one pair of files, relative to ``base``, as a check."""
    started = time.perf_counter()
    expected, actual = _resolve(base, pair.expected), _resolve(base, pair.actual)
    target = f"{pair.expected} vs {pair.actual}"
    if not actual.is_file():
        result = CheckResult(
            "data-compare",
            Category.FUNCTIONAL,
            Status.FAILED,
            target=target,
            message=f"{pair.actual} doesn't exist, so there was nothing to compare.",
            hint="Run the step that writes it first, or fix the path in [[tool.prodigyqa.data]].",
        )
    elif not expected.is_file():
        result = CheckResult(
            "data-compare",
            Category.FUNCTIONAL,
            Status.ERRORED,
            target=target,
            message=f"The expected file {pair.expected} doesn't exist.",
            hint=(
                f"Check {pair.actual} by hand, then approve it as the expected data: "
                f"copy it to {pair.expected} and commit it."
            ),
        )
    else:
        try:
            diff = compare(
                expected,
                actual,
                key=pair.key,
                ignore=pair.ignore,
                tolerance=pair.tolerance,
                sheet=pair.sheet or None,
            )
        except DataFileError as exc:
            result = CheckResult(
                "data-compare",
                Category.FUNCTIONAL,
                Status.ERRORED,
                target=target,
                message=str(exc),
                hint="Fix the file or the settings in [[tool.prodigyqa.data]].",
            )
        else:
            diff.expected, diff.actual = pair.expected, pair.actual
            result = diff.to_check()
    result.duration_s = round(time.perf_counter() - started, 3)
    return result


def check_data(pairs: Iterable[DataPair], base: Path) -> list[CheckResult]:
    """Compare every pair; paths are relative to ``base`` (the config file's folder)."""
    return [check_pair(pair, base) for pair in pairs]

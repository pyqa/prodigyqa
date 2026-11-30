"""Catch the file a click downloads, on Playwright or Selenium, and hand it back as a File.

``ui.download(...)`` is the way in. It runs what starts the download (an
element to click, or any function), waits for the browser to finish saving it,
and returns a :class:`~prodigyqa.files.File` to check.
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from prodigyqa.files import File

if TYPE_CHECKING:
    from playwright.sync_api import Page

__all__ = ["DOWNLOAD_TIMEOUT_S", "DownloadError", "Trigger", "playwright_download", "wait_for_new"]

DOWNLOAD_TIMEOUT_S = 30.0
"""How long ``ui.download()`` waits for a download to finish, unless told otherwise."""

_PARTIAL = (".crdownload", ".part", ".partial", ".download", ".tmp")
_POLL_S = 0.1


class Clickable(Protocol):
    """Anything with a ``click()``: a Playwright locator or a Selenium element."""

    def click(self) -> Any:
        """Click it."""


Trigger = Clickable | Callable[[], object]
"""What starts the download: an element to click, or a function that does it."""


class DownloadError(AssertionError):
    """No download started, it failed, or it didn't finish in time."""


def start(trigger: Trigger) -> None:
    """Click ``trigger`` if it is an element, or call it."""
    click = getattr(trigger, "click", None)
    if callable(click):
        click()
    elif callable(trigger):
        trigger()
    else:
        msg = f"ui.download() needs an element to click or a function to call, not {trigger!r}."
        raise TypeError(msg)


def folder(downloads: Path | None) -> Path:
    """Where to save downloads: the test's folder, or a new temporary one."""
    if downloads is None:
        return Path(tempfile.mkdtemp(prefix="prodigyqa-downloads-"))
    downloads.mkdir(parents=True, exist_ok=True)
    return downloads


def unique(directory: Path, name: str) -> Path:
    """``directory/name``, or ``name (2)``, ``name (3)``... when that file exists already."""
    safe = Path(name).name or "download"
    target = directory / safe
    stem, suffix = Path(safe).stem, Path(safe).suffix
    number = 2
    while target.exists():
        target = directory / f"{stem} ({number}){suffix}"
        number += 1
    return target


def playwright_download(
    page: Page, trigger: Trigger, downloads: Path | None, timeout: float | None
) -> File:
    """Start a download on a Playwright page, save it in ``downloads``, return the file."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    limit = DOWNLOAD_TIMEOUT_S if timeout is None else timeout
    try:
        with page.expect_download(timeout=limit * 1000) as info:
            start(trigger)
        download = info.value
    except PlaywrightTimeoutError:
        msg = (
            f"No download started within {limit:g}s. Check that the element starts a "
            "download, or give ui.download() a longer timeout."
        )
        raise DownloadError(msg) from None
    failure = download.failure()
    if failure:
        msg = f"The download of {download.suggested_filename} failed: {failure}"
        raise DownloadError(msg)
    target = unique(folder(downloads), download.suggested_filename)
    download.save_as(target)
    return File(target)


def finished(names: set[str]) -> bool:
    """True when none of ``names`` is a file the browser is still writing."""
    return not any(name.lower().endswith(_PARTIAL) for name in names)


def wait_for_new(
    listing: Callable[[], dict[str, int]],
    before: set[str],
    timeout: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Wait until one new file has appeared in ``listing()`` and stopped growing.

    Args:
        listing: The download folder now, as ``{name: size}``.
        before: The names that were there before the download started.
        timeout: Seconds to wait.
        clock: Time source, for tests.
        sleep: How to wait between looks, for tests.

    Returns:
        The new file's name.
    """
    deadline = clock() + timeout
    last: dict[str, int] | None = None
    while True:
        now = listing()
        new = {name: size for name, size in now.items() if name not in before}
        complete = {name: size for name, size in new.items() if finished({name})}
        if complete and finished(set(new)) and new == last:
            return max(complete, key=lambda name: (complete[name], name))
        if clock() >= deadline:
            if not new:
                msg = (
                    f"No download started within {timeout:g}s. Check that the element "
                    "starts a download, or give ui.download() a longer timeout."
                )
            else:
                msg = (
                    f"The download of {', '.join(sorted(new))} didn't finish within "
                    f"{timeout:g}s. Give ui.download() a longer timeout."
                )
            raise DownloadError(msg)
        last = new
        sleep(_POLL_S * 2)

"""Real-browser tests. They need ``prodigyqa[ui]`` and ``playwright install chromium``.

Locally they skip with a reason when no browser is installed. CI sets
``PRODIGYQA_REQUIRE_BROWSER=1`` so a missing browser fails instead of
silently skipping.
"""

from __future__ import annotations

import os
import sys
import threading
from collections.abc import Iterator
from functools import cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SITE = Path(__file__).parent / "site"


def _default_browsers_path() -> str:
    """Where Playwright keeps its browsers, read before any test moves HOME."""
    if custom := os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return custom
    if sys.platform == "win32":
        return str(
            Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ms-playwright"
        )
    if sys.platform == "darwin":
        return str(Path.home() / "Library/Caches/ms-playwright")
    return str(Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ms-playwright")


BROWSERS_PATH = _default_browsers_path()


@cache
def _browser_problem() -> str | None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return "playwright is not installed (uv sync --extra ui)"
    with sync_playwright() as p:
        if not Path(p.chromium.executable_path).exists():
            return "Chromium is not installed (uv run playwright install chromium)"
    return None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark everything in this folder ``ui`` so it can be selected or deselected."""
    for item in items:
        if Path(item.path).is_relative_to(Path(__file__).parent):
            item.add_marker(pytest.mark.ui)


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Skip, or fail in CI, when no browser is available."""
    if item.get_closest_marker("ui") is None:
        return
    problem = _browser_problem()
    if problem is None:
        return
    if os.environ.get("PRODIGYQA_REQUIRE_BROWSER") == "1":
        pytest.fail(f"Browser required but unavailable: {problem}", pytrace=False)
    pytest.skip(problem)


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture(scope="session")
def site_url() -> Iterator[str]:
    """Serve ``tests/browser/site`` on a random local port."""
    handler = partial(_QuietHandler, directory=str(SITE))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()

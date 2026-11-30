"""Watch and fake the network calls a page makes, on Playwright and on Selenium.

Use it through ``ui.network``:

.. code-block:: python

    def test_the_list_copes_with_a_slow_failing_api(ui):
        ui.network.fake("/api/items", status=503, delay=2)
        ui.open("https://shop.example/items")
        ui.expect(ui.find(text="Loading")).to_be_visible()
        ui.expect(ui.find(text="Try again later")).to_be_visible()


    def test_saving_calls_the_api(ui):
        ui.open("https://shop.example/items/1")
        with ui.network.expect("/api/items/1", method="PUT") as saved:
            ui.find(role="button", name="Save").click()
        assert saved.value.status == 200

It uses each tool's own interception: Playwright's routes, and WebDriver BiDi's
network module on Selenium, so no proxy sits between the browser and the site.
"""

from __future__ import annotations

import base64
import contextlib
import json as jsonlib
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

__all__ = ["Call", "Expected", "Fake", "Network", "NetworkError", "url_matcher"]

URLPattern = str | re.Pattern[str]
EXPECT_TIMEOUT_S = 10.0
_STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    409: "Conflict",
    422: "Unprocessable Content",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}


class NetworkError(AssertionError):
    """An expected call didn't happen, or a fake can't be set up. The message says why."""


# Matching URLs


def _glob(pattern: str) -> str:
    """A regex for a URL glob: ``**`` crosses slashes, ``*`` doesn't, ``{a,b}`` is either."""
    out: list[str] = []
    i = 0
    in_group = False
    while i < len(pattern):
        char = pattern[i]
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if char == "*":
            out.append("[^/]*")
        elif char == "{" and not in_group:
            out.append("(?:")
            in_group = True
        elif char == "}" and in_group:
            out.append(")")
            in_group = False
        elif char == "," and in_group:
            out.append("|")
        else:
            out.append(re.escape(char))
        i += 1
    if in_group:
        msg = f"The URL pattern {pattern!r} opens a {{ group it doesn't close."
        raise NetworkError(msg)
    return "".join(out)


def url_matcher(pattern: URLPattern) -> Callable[[str], bool]:
    """A test for URLs from a pattern, the way :meth:`Network.fake` reads it.

    - A regular expression is searched for anywhere in the URL.
    - A pattern starting with ``/`` is matched against the URL's path, so
      ``"/api/items"`` matches that path on any site.
    - Anything else is a glob matched against the whole URL, as Playwright
      reads globs: ``"**/api/items/*"``.

    The query string is ignored unless the pattern has a ``?`` in it.
    """
    if isinstance(pattern, re.Pattern):
        regex = pattern
        return lambda url: regex.search(url) is not None
    if not pattern:
        msg = "Give a URL pattern, like '/api/items' or '**/api/items/*'."
        raise NetworkError(msg)
    compiled = re.compile(_glob(pattern))
    by_path = pattern.startswith("/")
    with_query = "?" in pattern

    def matches(url: str) -> bool:
        parts = urlsplit(url)
        if by_path:
            target = parts.path + (f"?{parts.query}" if with_query and parts.query else "")
            return compiled.fullmatch(target) is not None
        if compiled.fullmatch(url) is not None:
            return True
        if with_query:
            return False
        bare = parts._replace(query="", fragment="").geturl()
        return compiled.fullmatch(bare) is not None

    return matches


# What the page did


@dataclass(frozen=True)
class Call:
    """One request the page made, and how it ended.

    Attributes:
        method: ``GET``, ``POST`` and so on.
        url: The full URL.
        status: The response's status, or None if the call failed.
        error: Why the call failed (for example ``net::ERR_FAILED``), or None.
        faked: True when a :class:`Fake` answered it.
        resource_type: ``fetch``, ``xhr``, ``document``, ``script`` and so on.
        body: What the page sent (on Playwright; None on Selenium).
    """

    method: str
    url: str
    status: int | None
    error: str | None = None
    faked: bool = False
    resource_type: str = "other"
    body: str | None = None

    @property
    def ok(self) -> bool:
        """True for a response with a status from 200 to 399."""
        return self.status is not None and 200 <= self.status < 400

    def json(self) -> Any:
        """The body the page sent, read as JSON."""
        if self.body is None:
            msg = f"No request body to read for {self.method} {self.url}."
            raise NetworkError(msg)
        return jsonlib.loads(self.body)


@dataclass
class Fake:
    """A fake answer to the calls that match it. Made by :meth:`Network.fake`."""

    pattern: URLPattern
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0
    fail: bool = False
    method: str | None = None
    times: int | None = None
    used: int = 0
    """How many calls this fake has answered."""

    def __post_init__(self) -> None:
        self._matches = url_matcher(self.pattern)
        self._stopped = False

    def stop(self) -> None:
        """Stop faking: later calls go to the real site (or to an older fake)."""
        self._stopped = True

    @property
    def active(self) -> bool:
        """Whether it still answers calls."""
        return not self._stopped and (self.times is None or self.used < self.times)

    def applies(self, method: str, url: str) -> bool:
        """Whether it would answer ``method url`` now."""
        if not self.active or not self._matches(url):
            return False
        return self.method is None or self.method == method.upper()

    def response_headers(self, origin: str | None) -> dict[str, str]:
        """The headers to answer with, with CORS headers for a call from another site."""
        headers = dict(self.headers)
        names = {name.lower() for name in headers}
        if origin and "access-control-allow-origin" not in names:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
            headers.setdefault("Access-Control-Expose-Headers", "*")
        return headers

    @property
    def reason(self) -> str:
        """The status's reason phrase, like ``Service Unavailable``."""
        return _STATUS_TEXT.get(self.status, "Faked")


def _preflight_headers(request_headers: dict[str, str]) -> dict[str, str]:
    """The answer to a browser's CORS check before a faked call from another site."""
    lower = {k.lower(): v for k, v in request_headers.items()}
    return {
        "Access-Control-Allow-Origin": lower.get("origin", "*"),
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Allow-Methods": lower.get("access-control-request-method", "*"),
        "Access-Control-Allow-Headers": lower.get("access-control-request-headers", "*"),
        "Access-Control-Max-Age": "0",
    }


def _is_preflight(method: str, headers: dict[str, str]) -> bool:
    names = {k.lower() for k in headers}
    return method.upper() == "OPTIONS" and "access-control-request-method" in names


class Expected:
    """The call :meth:`Network.expect` waited for, once the ``with`` block ends."""

    def __init__(self) -> None:
        self._call: Call | None = None

    @property
    def value(self) -> Call:
        """The call, available after the ``with`` block."""
        if self._call is None:
            msg = "The call isn't known until the end of the with block."
            raise NetworkError(msg)
        return self._call


class Network:
    """What the page sends and receives, and fakes for any of it.

    Recording starts the first time a test uses ``ui.network``, so use it
    before :meth:`~prodigyqa.ui.UI.open` to see every call the page makes.
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._fakes: list[Fake] = []
        self._calls: list[Call] = []
        self._lock = threading.Lock()
        self._clock = clock

    # Faking

    def fake(
        self,
        url: URLPattern,
        *,
        status: int = 200,
        json: Any = None,
        body: str | bytes | None = None,
        headers: dict[str, str] | None = None,
        delay: float = 0,
        fail: bool = False,
        method: str | None = None,
        times: int | None = None,
    ) -> Fake:
        """Answer the page's calls to ``url`` yourself, without reaching the site.

        .. code-block:: python

            ui.network.fake("/api/items", json=[{"id": 1, "name": "Pen"}])
            ui.network.fake("/api/cart", status=500)
            ui.network.fake("**/recommendations*", delay=5)
            ui.network.fake("/api/pay", fail=True)  # as if the network dropped

        The newest fake that matches a call answers it. Calls from another site
        get the CORS headers a browser needs to accept the answer.

        Args:
            url: Which calls to answer: ``"/api/items"`` (a path on any site),
                a glob for the whole URL (``"**/api/*"``), or a regular expression.
            status: The status to answer with.
            json: A body to send as JSON.
            body: A body to send as is (text or bytes), instead of ``json``.
            headers: Response headers. Content-Type is set from ``json`` or ``body``.
            delay: Seconds to wait before answering, to test slow responses.
            fail: Fail the call as a dropped connection would, instead of answering.
            method: Only answer this method, like ``"POST"``; any method by default.
            times: Answer this many calls, then let the rest through.

        Returns:
            The :class:`Fake`: ``.used`` counts the calls it answered, ``.stop()`` ends it.
        """
        if json is not None and body is not None:
            msg = "Give json or body, not both."
            raise NetworkError(msg)
        if delay < 0 or (times is not None and times < 1):
            msg = "delay can't be negative, and times must be at least 1."
            raise NetworkError(msg)
        sent = dict(headers or {})
        names = {name.lower() for name in sent}
        if json is not None:
            data = jsonlib.dumps(json).encode()
            if "content-type" not in names:
                sent["Content-Type"] = "application/json"
        elif isinstance(body, str):
            data = body.encode()
            if "content-type" not in names:
                sent["Content-Type"] = "text/plain; charset=utf-8"
        else:
            data = body or b""
        fake = Fake(
            url,
            status=status,
            body=data,
            headers=sent,
            delay=delay,
            fail=fail,
            method=method.upper() if method else None,
            times=times,
        )
        self._start()
        self._intercept()
        with self._lock:
            self._fakes.append(fake)
        return fake

    def stop_faking(self) -> None:
        """Stop every fake, so all calls reach the site again."""
        with self._lock:
            for fake in self._fakes:
                fake.stop()

    def _faking(self, url: str) -> bool:
        with self._lock:
            return any(fake.active and fake._matches(url) for fake in self._fakes)

    def _take(self, method: str, url: str) -> Fake | None:
        """The fake that answers this call, counted as used, or None."""
        with self._lock:
            for fake in reversed(self._fakes):
                if fake.applies(method, url):
                    fake.used += 1
                    return fake
        return None

    # Watching

    def calls(self, url: URLPattern | None = None, *, method: str | None = None) -> list[Call]:
        """The calls the page has made so far, oldest first, optionally only some of them.

        .. code-block:: python

            assert not ui.network.calls("/api/track")
            [search] = ui.network.calls("/api/search", method="GET")
        """
        self._start()
        self._pump(0)
        matches = url_matcher(url) if url is not None else None
        wanted = method.upper() if method else None
        with self._lock:
            calls = list(self._calls)
        return [
            call
            for call in calls
            if (matches is None or matches(call.url)) and (wanted is None or call.method == wanted)
        ]

    def failed(self) -> list[Call]:
        """Calls that failed or got a 4xx or 5xx answer, faked ones included."""
        return [call for call in self.calls() if not call.ok]

    @contextlib.contextmanager
    def expect(
        self, url: URLPattern, *, method: str | None = None, timeout: float | None = None
    ) -> Iterator[Expected]:
        """Wait for a call the code in the ``with`` block makes the page send.

        .. code-block:: python

            with ui.network.expect("/api/items", method="POST") as saved:
                ui.find(role="button", name="Save").click()
            assert saved.value.status == 201

        Args:
            url: The call to wait for, as in :meth:`fake`.
            method: Only a call with this method.
            timeout: Seconds to wait after the block ends (default 10).
        """
        self._start()
        self._pump(0)
        with self._lock:
            start = len(self._calls)
        expected = Expected()
        yield expected
        matches = url_matcher(url)
        wanted = method.upper() if method else None
        limit = EXPECT_TIMEOUT_S if timeout is None else timeout
        deadline = self._clock() + limit
        while True:
            with self._lock:
                new = self._calls[start:]
            for call in new:
                if matches(call.url) and (wanted is None or call.method == wanted):
                    expected._call = call
                    return
            if self._clock() >= deadline:
                break
            self._pump(0.05)
        seen = ", ".join(f"{c.method} {c.url}" for c in new[-5:]) or "none"
        what = f"{wanted} {url}" if wanted else str(url)
        msg = (
            f"The page didn't call {what} within {limit:g}s. Calls it made meanwhile: {seen}. "
            "Check the URL pattern, or that the action really sends the request."
        )
        raise NetworkError(msg)

    def _record(self, call: Call) -> None:
        with self._lock:
            self._calls.append(call)

    # Per backend

    def _start(self) -> None:
        """Start recording, once."""

    def _intercept(self) -> None:
        """Start intercepting calls for the fakes, once."""

    def _pump(self, seconds: float) -> None:
        """Let the browser's events arrive for ``seconds``."""


def _body(data: bytes) -> Any:
    """A body in BiDi's form: text when it is text, base64 otherwise."""
    try:
        return {"type": "string", "value": data.decode()}
    except UnicodeDecodeError:
        return {"type": "base64", "value": base64.b64encode(data).decode()}


class PlaywrightNetwork(Network):
    """``ui.network`` on Playwright, through ``page.route`` and the page's events."""

    def __init__(self, page: Any) -> None:
        super().__init__()
        self._page = page
        self._recording = False
        self._routing = False
        self._faked: list[Any] = []

    def _start(self) -> None:
        if self._recording:
            return
        self._recording = True
        self._page.on("response", self._on_response)
        self._page.on("requestfailed", self._on_failed)

    def _intercept(self) -> None:
        if self._routing:
            return
        self._routing = True
        self._page.route(self._faking, self._on_route)

    def _pump(self, seconds: float) -> None:
        self._page.wait_for_timeout(seconds * 1000)

    def _was_faked(self, request: Any) -> bool:
        return any(request is faked for faked in self._faked)

    def _on_response(self, response: Any) -> None:
        request = response.request
        if self._was_faked(request):
            return
        self._record(
            Call(
                request.method,
                request.url,
                response.status,
                resource_type=request.resource_type,
                body=request.post_data,
            )
        )

    def _on_failed(self, request: Any) -> None:
        if self._was_faked(request):
            return
        self._record(
            Call(
                request.method,
                request.url,
                None,
                error=request.failure or "failed",
                resource_type=request.resource_type,
                body=request.post_data,
            )
        )

    def _on_route(self, route: Any, request: Any) -> None:
        headers = request.headers
        if _is_preflight(request.method, headers):
            route.fulfill(status=204, headers=_preflight_headers(headers))
            return
        fake = self._take(request.method, request.url)
        if fake is None:
            route.fallback()
            return
        if fake.delay:
            self._page.wait_for_timeout(fake.delay * 1000)
        self._faked.append(request)
        call = Call(
            request.method,
            request.url,
            None if fake.fail else fake.status,
            error="failed" if fake.fail else None,
            faked=True,
            resource_type=request.resource_type,
            body=request.post_data,
        )
        self._record(call)
        if fake.fail:
            route.abort("failed")
            return
        route.fulfill(
            status=fake.status,
            headers=fake.response_headers(headers.get("origin")),
            body=fake.body,
        )


BIDI_HINT = (
    "ui.network on Selenium needs WebDriver BiDi: Selenium 4.54 or later with Chrome, Edge "
    "or Firefox, and on a Selenium Grid, a recent Grid 4 release."
)


class SeleniumNetwork(Network):
    """``ui.network`` on Selenium, through WebDriver BiDi's network module."""

    def __init__(self, driver: Any) -> None:
        super().__init__()
        self._driver = driver
        self._recording = False
        self._routing = False
        self._faked: set[str] = set()

    def _network(self) -> Any:
        try:
            return self._driver.network
        except Exception as exc:  # every way BiDi can be missing ends here
            raise NetworkError(BIDI_HINT) from exc

    def _start(self) -> None:
        if self._recording:
            return
        network = self._network()
        network.add_event_handler("response_completed", self._on_response)
        network.add_event_handler("fetch_error", self._on_failed)
        self._recording = True

    def _intercept(self) -> None:
        if self._routing:
            return
        self._network().add_request_handler(self._on_request)
        self._routing = True

    def _pump(self, seconds: float) -> None:
        if seconds:
            time.sleep(seconds)

    def _open(self, url: str) -> bool:
        """Go to ``url`` through BiDi while calls are held for the fakes; False otherwise.

        ChromeDriver runs a classic navigation and the BiDi commands that release a held
        request one after the other, so a classic ``get`` would wait forever for a page
        whose own request is held.
        """
        if not self._routing:
            return False
        self._driver.browsing_context.navigate(
            context=self._driver.current_window_handle, url=url, wait="complete"
        )
        return True

    def _call(self, event: Any, status: int | None, error: str | None) -> Call | None:
        from prodigyqa.nfr.probe import _field, bidi_resource_type

        request = _field(event, "request") or {}
        if str(request.get("request")) in self._faked:
            return None
        return Call(
            str(request.get("method") or "GET"),
            str(request.get("url") or ""),
            status,
            error=error,
            resource_type=bidi_resource_type(request),
        )

    def _on_response(self, event: Any) -> None:
        from prodigyqa.nfr.probe import _field

        response = _field(event, "response") or {}
        call = self._call(event, int(response.get("status") or 0), None)
        if call is not None:
            self._record(call)

    def _on_failed(self, event: Any) -> None:
        from prodigyqa.nfr.probe import _field

        call = self._call(event, None, str(_field(event, "error_text") or "failed"))
        if call is not None:
            self._record(call)

    def _on_request(self, request: Any) -> None:
        method = str(request.method or "GET")
        headers = dict(request.headers or {})
        if _is_preflight(method, headers):
            if self._faking(request.url):
                request.provide_response(status=204, headers=_preflight_headers(headers))
            return
        fake = self._take(method, request.url)
        if fake is None:
            return  # Selenium continues it
        if fake.delay:
            time.sleep(fake.delay)  # each event runs in its own thread
        raw = getattr(request, "_params", {}) or {}
        self._faked.add(str((raw.get("request") or {}).get("request")))
        self._record(
            Call(
                method,
                request.url,
                None if fake.fail else fake.status,
                error="failed" if fake.fail else None,
                faked=True,
                resource_type=str(request.resource_type or "other"),
            )
        )
        if fake.fail:
            request.fail()
            return
        origin = next((v for k, v in headers.items() if k.lower() == "origin"), None)
        request.provide_response(
            status=fake.status,
            headers=fake.response_headers(origin),
            body=_body(fake.body),
            reason_phrase=fake.reason,
        )

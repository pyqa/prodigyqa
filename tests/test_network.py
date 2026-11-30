"""Watching and faking network calls, with fake Playwright pages and fake BiDi drivers."""

from __future__ import annotations

import re
from typing import Any

import pytest

from prodigyqa.ui import UI
from prodigyqa.ui.network import (
    Call,
    Expected,
    Fake,
    Network,
    NetworkError,
    PlaywrightNetwork,
    SeleniumNetwork,
    url_matcher,
)
from prodigyqa.ui.selenium import SeleniumUI

# Matching URLs


@pytest.mark.parametrize(
    ("pattern", "url", "expected"),
    [
        ("/api/items", "https://shop.example/api/items", True),
        ("/api/items", "https://shop.example/api/items?page=2", True),
        ("/api/items", "https://shop.example/api/items/1", False),
        ("/api/items", "https://shop.example/v2/api/items", False),
        ("/api/items/*", "https://shop.example/api/items/1", True),
        ("/api/items/*", "https://shop.example/api/items/1/notes", False),
        ("/api/**", "https://shop.example/api/items/1/notes", True),
        ("/search?q=pen", "https://shop.example/search?q=pen", True),
        ("/search?q=pen", "https://shop.example/search?q=ink", False),
        ("**/api/items", "https://shop.example/api/items?page=2", True),
        ("**/api/items", "https://shop.example/api/items#top", True),
        ("**/api/items?page=*", "https://shop.example/api/items?page=2", True),
        ("**/api/items?page=*", "https://shop.example/api/items", False),
        ("https://shop.example/api/{items,cart}", "https://shop.example/api/cart", True),
        ("https://shop.example/api/{items,cart}", "https://shop.example/api/user", False),
        ("https://shop.example/a.b", "https://shop.example/aXb", False),
        (re.compile(r"/api/items/\d+$"), "https://shop.example/api/items/12", True),
        (re.compile(r"/api/items/\d+$"), "https://shop.example/api/items/x", False),
    ],
)
def test_url_patterns(pattern: Any, url: str, expected: bool) -> None:
    assert url_matcher(pattern)(url) is expected


@pytest.mark.parametrize(("pattern", "message"), [("", "Give a URL pattern"), ("/a/{b,c", "{")])
def test_a_bad_pattern_says_what_is_wrong(pattern: str, message: str) -> None:
    with pytest.raises(NetworkError, match=re.escape(message)):
        url_matcher(pattern)


# Fakes, without a browser


class Quiet(Network):
    """A network with no browser behind it."""

    def __init__(self) -> None:
        self.now = 0.0
        super().__init__(clock=lambda: self.now)
        self.started = 0
        self.intercepting = 0
        self.on_pump: list[Call] = []

    def _start(self) -> None:
        self.started += 1

    def _intercept(self) -> None:
        self.intercepting += 1

    def _pump(self, seconds: float) -> None:
        self.now += seconds
        if seconds and self.on_pump:
            self._record(self.on_pump.pop(0))


def test_a_json_fake_sets_its_body_and_content_type() -> None:
    fake = Quiet().fake("/api/items", json=[{"id": 1}])
    assert fake.body == b'[{"id": 1}]'
    assert fake.headers == {"Content-Type": "application/json"}
    assert fake.status == 200
    assert fake.reason == "OK"


def test_text_and_bytes_bodies() -> None:
    network = Quiet()
    assert network.fake("/a", body="hi").headers == {"Content-Type": "text/plain; charset=utf-8"}
    raw = network.fake("/b", body=b"\x00\x01", status=418)
    assert raw.body == b"\x00\x01"
    assert raw.headers == {}
    assert raw.reason == "Faked"
    own = network.fake("/c", json={}, headers={"content-type": "application/problem+json"})
    assert own.headers == {"content-type": "application/problem+json"}


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"json": [], "body": "x"}, "json or body, not both"),
        ({"delay": -1}, "delay can't be negative"),
        ({"times": 0}, "times must be at least 1"),
    ],
)
def test_a_fake_that_makes_no_sense_is_refused(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(NetworkError, match=message):
        Quiet().fake("/api", **kwargs)


def test_the_newest_matching_fake_answers_until_it_runs_out() -> None:
    network = Quiet()
    general = network.fake("/api/**", status=500)
    once = network.fake("/api/items", status=200, times=1)
    posts = network.fake("/api/items", status=201, method="post")
    assert network.started == 3
    assert network.intercepting == 3
    assert network._take("POST", "https://x.example/api/items") is posts
    assert network._take("GET", "https://x.example/api/items") is once
    assert network._take("GET", "https://x.example/api/items") is general
    assert (once.used, once.active, general.used) == (1, False, 1)
    posts.stop()
    assert network._take("POST", "https://x.example/api/items") is general
    network.stop_faking()
    assert network._take("GET", "https://x.example/api/items") is None
    assert not network._faking("https://x.example/api/items")


def test_cross_site_answers_get_cors_headers() -> None:
    fake = Fake("/api", headers={"X-Id": "1"})
    assert fake.response_headers(None) == {"X-Id": "1"}
    assert fake.response_headers("https://app.example") == {
        "X-Id": "1",
        "Access-Control-Allow-Origin": "https://app.example",
        "Access-Control-Allow-Credentials": "true",
        "Access-Control-Expose-Headers": "*",
    }
    own = Fake("/api", headers={"access-control-allow-origin": "*"})
    assert own.response_headers("https://app.example") == {"access-control-allow-origin": "*"}


# Watching, without a browser


def call(url: str, method: str = "GET", status: int | None = 200, **extra: Any) -> Call:
    return Call(method, url, status, **extra)


def test_calls_can_be_filtered_by_url_and_method() -> None:
    network = Quiet()
    for made in (
        call("https://x.example/api/items"),
        call("https://x.example/api/items", "POST", 201),
        call("https://x.example/app.js", resource_type="script"),
        call("https://x.example/api/cart", status=None, error="net::ERR_FAILED"),
        call("https://x.example/api/user", status=404),
    ):
        network._record(made)
    assert len(network.calls()) == 5
    assert [c.method for c in network.calls("/api/items")] == ["GET", "POST"]
    assert [c.status for c in network.calls("/api/items", method="post")] == [201]
    assert [c.url.rsplit("/", 1)[1] for c in network.failed()] == ["cart", "user"]


def test_a_call_reads_its_body_as_json() -> None:
    assert call("https://x.example/a", "POST", body='{"qty": 2}').json() == {"qty": 2}
    with pytest.raises(NetworkError, match="No request body to read for GET"):
        call("https://x.example/a").json()


def test_expect_waits_for_a_call_made_during_the_block() -> None:
    network = Quiet()
    network._record(call("https://x.example/api/items"))  # before the block: not counted
    network.on_pump = [
        call("https://x.example/app.js"),
        call("https://x.example/api/items", "PUT"),
    ]
    with network.expect("/api/items", method="put") as saved:
        pass
    assert saved.value.method == "PUT"


def test_expect_says_what_the_page_did_instead() -> None:
    network = Quiet()
    network.on_pump = [call("https://x.example/api/item")]
    with (
        pytest.raises(NetworkError, match=r"didn't call POST /api/items within 1s.*GET https"),
        network.expect("/api/items", method="POST", timeout=1),
    ):
        pass


def test_the_expected_call_is_only_known_after_the_block() -> None:
    with pytest.raises(NetworkError, match="end of the with block"):
        _ = Expected().value


# Playwright, with a fake page


class Request:
    def __init__(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        post_data: str | None = None,
    ) -> None:
        self.url = url
        self.method = method
        self.headers = headers or {}
        self.post_data = post_data
        self.resource_type = "fetch"
        self.failure = "net::ERR_CONNECTION_RESET"


class Response:
    def __init__(self, request: Request, status: int) -> None:
        self.request = request
        self.status = status


class Route:
    def __init__(self) -> None:
        self.did: list[tuple[str, Any]] = []

    def fulfill(self, **kwargs: Any) -> None:
        self.did.append(("fulfill", kwargs))

    def abort(self, code: str) -> None:
        self.did.append(("abort", code))

    def fallback(self) -> None:
        self.did.append(("fallback", None))


class Page:
    def __init__(self) -> None:
        self.handlers: dict[str, Any] = {}
        self.routes: list[tuple[Any, Any]] = []
        self.waited: list[float] = []

    def on(self, event: str, handler: Any) -> None:
        self.handlers[event] = handler

    def route(self, matcher: Any, handler: Any) -> None:
        self.routes.append((matcher, handler))

    def wait_for_timeout(self, ms: float) -> None:
        self.waited.append(ms)

    def send(self, request: Request) -> Route:
        """What Playwright does with a request: route it if a route matches."""
        route = Route()
        for matcher, handler in self.routes:
            if matcher(request.url):
                handler(route, request)
                return route
        route.did.append(("network", None))
        return route


def test_ui_network_records_from_the_first_use() -> None:
    page = Page()
    ui = UI(page)  # type: ignore[arg-type]
    assert ui.network is ui.network
    assert set(page.handlers) == {"response", "requestfailed"}
    assert page.routes == []


def test_playwright_records_responses_and_failures() -> None:
    page = Page()
    network = PlaywrightNetwork(page)
    network._start()
    network._start()
    sent = Request("https://x.example/api/items", "POST", post_data='{"a": 1}')
    page.handlers["response"](Response(sent, 201))
    page.handlers["requestfailed"](Request("https://x.example/img.png"))
    assert network.calls() == [
        Call("POST", "https://x.example/api/items", 201, resource_type="fetch", body='{"a": 1}'),
        Call(
            "GET",
            "https://x.example/img.png",
            None,
            error="net::ERR_CONNECTION_RESET",
            resource_type="fetch",
        ),
    ]
    assert page.waited == [0]


def test_playwright_answers_with_the_fake() -> None:
    page = Page()
    network = PlaywrightNetwork(page)
    network.fake("/api/items", json=[1], status=201, delay=0.5)
    network.fake("/api/other")
    assert len(page.routes) == 1
    request = Request("https://api.example/api/items", headers={"origin": "https://x.example"})
    route = page.send(request)
    assert route.did == [
        (
            "fulfill",
            {
                "status": 201,
                "headers": {
                    "Content-Type": "application/json",
                    "Access-Control-Allow-Origin": "https://x.example",
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Expose-Headers": "*",
                },
                "body": b"[1]",
            },
        )
    ]
    assert page.waited == [500]
    page.handlers["response"](Response(request, 201))  # Playwright reports it too
    assert network.calls() == [
        Call("GET", "https://api.example/api/items", 201, faked=True, resource_type="fetch")
    ]
    assert page.send(Request("https://x.example/app.js")).did == [("network", None)]


def test_playwright_fails_a_call_and_lets_the_rest_through() -> None:
    page = Page()
    network = PlaywrightNetwork(page)
    network.fake("/api/pay", fail=True, times=1)
    request = Request("https://x.example/api/pay", "POST")
    assert page.send(request).did == [("abort", "failed")]
    page.handlers["requestfailed"](request)
    [failed] = network.calls()
    assert (failed.status, failed.error, failed.faked) == (None, "failed", True)
    assert page.send(Request("https://x.example/api/pay")).did == [("network", None)]


def test_playwright_falls_back_when_no_fake_takes_the_method() -> None:
    page = Page()
    network = PlaywrightNetwork(page)
    network.fake("/api/items", method="POST")
    assert page.send(Request("https://x.example/api/items")).did == [("fallback", None)]


def test_playwright_answers_a_cors_check_for_a_faked_url() -> None:
    page = Page()
    network = PlaywrightNetwork(page)
    network.fake("/api/items", method="PUT")
    check = Request(
        "https://api.example/api/items",
        "OPTIONS",
        {
            "Origin": "https://x.example",
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    [(action, sent)] = page.send(check).did
    assert action == "fulfill"
    assert sent["status"] == 204
    assert sent["headers"]["Access-Control-Allow-Origin"] == "https://x.example"
    assert sent["headers"]["Access-Control-Allow-Methods"] == "PUT"
    assert sent["headers"]["Access-Control-Allow-Headers"] == "content-type"
    assert network.calls() == []


# Selenium, with fake BiDi objects


class BiDiRequest:
    def __init__(
        self, url: str, method: str = "GET", headers: dict[str, str] | None = None
    ) -> None:
        self.url = url
        self.method = method
        self.headers = headers or {}
        self.resource_type = "fetch"
        self._params = {"request": {"request": "req-1", "url": url}}
        self.did: list[tuple[str, Any]] = []

    def provide_response(self, **kwargs: Any) -> None:
        self.did.append(("respond", kwargs))

    def fail(self) -> None:
        self.did.append(("fail", None))


class BiDiNetwork:
    def __init__(self) -> None:
        self.events: dict[str, Any] = {}
        self.request_handlers: list[Any] = []

    def add_event_handler(self, event: str, callback: Any) -> int:
        self.events[event] = callback
        return 1

    def add_request_handler(self, callback: Any) -> str:
        self.request_handlers.append(callback)
        return "request-handler-1"


class BiDiContexts:
    def __init__(self) -> None:
        self.navigated: list[dict[str, Any]] = []

    def navigate(self, **kwargs: Any) -> None:
        self.navigated.append(kwargs)


class BiDiDriver:
    def __init__(self) -> None:
        self.network = BiDiNetwork()
        self.browsing_context = BiDiContexts()
        self.current_window_handle = "tab-1"
        self.got: list[str] = []

    def get(self, url: str) -> None:
        self.got.append(url)


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    calls: list[float] = []
    monkeypatch.setattr("prodigyqa.ui.network.time.sleep", calls.append)
    return calls


def test_selenium_ui_network_records_through_bidi() -> None:
    driver = BiDiDriver()
    ui = SeleniumUI(driver)  # type: ignore[arg-type]
    network = ui.network
    assert network is ui.network
    assert set(driver.network.events) == {"response_completed", "fetch_error"}
    request = {"request": "r1", "url": "https://x.example/api", "method": "POST"}
    driver.network.events["response_completed"](
        {"request": {**request, "initiatorType": "fetch"}, "response": {"status": 201}}
    )
    driver.network.events["fetch_error"]({"request": request, "errorText": "net::ERR_FAILED"})
    assert network.calls() == [
        Call("POST", "https://x.example/api", 201, resource_type="fetch"),
        Call("POST", "https://x.example/api", None, error="net::ERR_FAILED", resource_type="other"),
    ]


def test_selenium_answers_with_the_fake(slept: list[float]) -> None:
    driver = BiDiDriver()
    network = SeleniumNetwork(driver)
    network.fake("/api/items", body="hi", status=503, delay=2)
    network.fake("/api/img", body=b"\xff\xd8")
    [handler] = driver.network.request_handlers
    request = BiDiRequest("https://x.example/api/items", headers={"Origin": "https://x.example"})
    handler(request)
    assert slept == [2]
    assert request.did == [
        (
            "respond",
            {
                "status": 503,
                "headers": {
                    "Content-Type": "text/plain; charset=utf-8",
                    "Access-Control-Allow-Origin": "https://x.example",
                    "Access-Control-Allow-Credentials": "true",
                    "Access-Control-Expose-Headers": "*",
                },
                "body": {"type": "string", "value": "hi"},
                "reason_phrase": "Service Unavailable",
            },
        )
    ]
    image = BiDiRequest("https://x.example/api/img")
    handler(image)
    assert image.did[0][1]["body"] == {"type": "base64", "value": "/9g="}
    # BiDi reports the faked call too; it is counted once
    driver.network.events["response_completed"](
        {"request": {"request": "req-1", "url": request.url}, "response": {"status": 503}}
    )
    assert [(c.status, c.faked) for c in network.calls()] == [(503, True), (200, True)]


def test_selenium_fails_a_call_and_lets_the_rest_through(slept: list[float]) -> None:
    driver = BiDiDriver()
    network = SeleniumNetwork(driver)
    network.fake("/api/pay", fail=True)
    [handler] = driver.network.request_handlers
    paid = BiDiRequest("https://x.example/api/pay", "POST")
    handler(paid)
    assert paid.did == [("fail", None)]
    other = BiDiRequest("https://x.example/app.js")
    handler(other)
    assert other.did == []
    assert slept == []
    [failed] = network.calls()
    assert (failed.method, failed.error, failed.faked) == ("POST", "failed", True)


def test_selenium_answers_a_cors_check_only_for_a_faked_url() -> None:
    driver = BiDiDriver()
    network = SeleniumNetwork(driver)
    network.fake("/api/items")
    [handler] = driver.network.request_handlers
    headers = {"Origin": "https://x.example", "Access-Control-Request-Method": "POST"}
    check = BiDiRequest("https://api.example/api/items", "OPTIONS", headers)
    handler(check)
    assert check.did[0][1]["status"] == 204
    other = BiDiRequest("https://api.example/api/cart", "OPTIONS", headers)
    handler(other)
    assert other.did == []


def test_selenium_without_bidi_says_how_to_fix_it() -> None:
    class Classic:
        @property
        def network(self) -> Any:
            raise AttributeError("network")

    with pytest.raises(NetworkError, match="needs WebDriver BiDi"):
        SeleniumNetwork(Classic()).calls()


def test_selenium_waits_by_sleeping(slept: list[float]) -> None:
    network = SeleniumNetwork(BiDiDriver())
    network._pump(0)
    network._pump(0.05)
    assert slept == [0.05]


def test_selenium_opens_pages_through_bidi_once_it_fakes_calls() -> None:
    driver = BiDiDriver()
    ui = SeleniumUI(driver)  # type: ignore[arg-type]
    ui.open("https://x.example/")
    _ = ui.network
    ui.open("https://x.example/watched")
    assert driver.got == ["https://x.example/", "https://x.example/watched"]
    ui.network.fake("/api/items")
    ui.open("https://x.example/items")
    assert driver.got == ["https://x.example/", "https://x.example/watched"]
    assert driver.browsing_context.navigated == [
        {"context": "tab-1", "url": "https://x.example/items", "wait": "complete"}
    ]

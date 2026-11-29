"""The probe, driven by fake Playwright objects. Real-browser coverage is in tests/browser."""

from __future__ import annotations

import sys
from typing import Any

import pytest

from prodigyqa.nfr import probe as probe_module
from prodigyqa.nfr.probe import PageProbe

REAL_AXE_SCRIPT = probe_module._axe_script


class FakeRequest:
    def __init__(
        self, url: str, frame: Any = None, *, navigation: bool = False, failure: str | None = None
    ) -> None:
        self.url = url
        self.frame = frame
        self.resource_type = "document" if navigation else "script"
        self.failure = failure
        self.headers: dict[str, str] = {}
        self._navigation = navigation

    def is_navigation_request(self) -> bool:
        return self._navigation


class NoFrameRequest(FakeRequest):
    @property
    def frame(self) -> Any:
        raise RuntimeError("service worker")

    @frame.setter
    def frame(self, _value: Any) -> None:
        pass


class FakeResponse:
    def __init__(self, request: FakeRequest, status: int, headers: dict[str, str] | None = None):
        self.request = request
        self.url = request.url
        self.status = status
        self._headers = headers or {}
        self.headers = self._headers

    def all_headers(self) -> dict[str, str]:
        return self._headers


class FakeMessage:
    def __init__(self, kind: str, text: str) -> None:
        self.type = kind
        self.text = text


class FakeError:
    name = "TypeError"
    message = "x is undefined"


class FakeContext:
    def cookies(self, _urls: list[str]) -> list[dict[str, Any]]:
        return [{"name": "sid", "secure": False, "httpOnly": True, "sameSite": "None"}]


class FakePage:
    def __init__(self, axe_result: dict[str, Any] | Exception | None = None) -> None:
        self.main_frame = object()
        self.url = "https://shop.example/cart?token=secret"
        self.context = FakeContext()
        self.handlers: dict[str, Any] = {}
        self.axe_result = axe_result
        self.evaluated: list[Any] = []

    def on(self, event: str, handler: Any) -> None:
        self.handlers[event] = handler

    def emit(self, event: str, payload: Any) -> None:
        self.handlers[event](payload)

    def evaluate(self, script: str, arg: Any = None) -> Any:
        self.evaluated.append(arg)
        if "performance" in script:
            return {"lcp_ms": 900, "cls": 0, "ttfb_ms": 50}
        if script.startswith("(options)"):
            if isinstance(self.axe_result, Exception):
                raise self.axe_result
            return self.axe_result
        return None  # injecting axe itself


AXE_RESULT = {
    "violations": [
        {
            "id": "image-alt",
            "impact": "critical",
            "help": "Images must have alternative text",
            "helpUrl": "https://dequeuniversity.com/rules/axe/4.14/image-alt",
            "nodes": [{"target": ["img"], "html": "<img src='/u/42/avatar.png'>"}],
        }
    ],
    "passes": [{"id": "label", "nodes": [{"html": "<input>"}]}],
    "testEngine": {"version": "4.14.0"},
}


@pytest.fixture(autouse=True)
def fake_axe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in for the bundled axe script, so these tests don't need the ui extra."""
    monkeypatch.setattr(probe_module, "_axe_script", lambda: "/* axe */")


def _load(page: FakePage) -> FakeRequest:
    document = FakeRequest(page.url, page.main_frame, navigation=True)
    page.emit("request", document)
    return document


def test_collects_one_visit_without_secrets() -> None:
    page = FakePage(AXE_RESULT)
    probe = PageProbe(page)  # type: ignore[arg-type]
    page.emit("console", FakeMessage("error", "old visit"))
    document = _load(page)  # a new navigation drops the previous page's events
    page.emit("request", FakeRequest("http://cdn.example/a.js", page.main_frame))
    page.emit("request", NoFrameRequest("https://shop.example/sw.js"))
    page.emit("response", FakeResponse(document, 500))
    page.emit("response", FakeResponse(FakeRequest("https://shop.example/x?k=1"), 404))
    page.emit("response", FakeResponse(FakeRequest("https://shop.example/ok"), 200))
    page.emit("requestfailed", FakeRequest("https://shop.example/t", failure="net::ERR_FAILED"))
    page.emit("console", FakeMessage("warning", "ignored"))
    page.emit("console", FakeMessage("error", "boom"))
    page.emit("pageerror", FakeError())

    headers = {"Set-Cookie": "sid=abc", "X-Content-Type-Options": "nosniff"}
    visit = probe.collect(FakeResponse(document, 200, headers))  # type: ignore[arg-type]

    assert visit.url == "https://shop.example/cart"
    assert visit.status == 200
    assert visit.headers == {"x-content-type-options": "nosniff"}
    assert visit.cookies[0].name == "sid"
    assert visit.timings == {"lcp_ms": 900.0, "cls": 0.0, "ttfb_ms": 50.0}
    assert visit.console_errors == ["boom"]
    assert visit.page_errors == ["TypeError: x is undefined"]
    kinds = [(i.kind, i.url) for i in visit.request_issues]
    assert kinds == [
        ("mixed-content", "http://cdn.example/a.js"),
        ("http-error", "https://shop.example/x"),
        ("failed", "https://shop.example/t"),
    ]
    assert visit.axe is not None
    assert visit.axe["axe_version"] == "4.14.0"
    assert visit.axe["violations"][0]["nodes"] == [{"target": ["img"]}]  # no page HTML
    assert visit.axe["passes"] == [{"id": "label"}]
    assert page.evaluated[-1]["runOnly"]["values"][-1] == "wcag22aa"


def test_event_lists_are_capped() -> None:
    page = FakePage(AXE_RESULT)
    probe = PageProbe(page)  # type: ignore[arg-type]
    _load(page)
    for i in range(200):
        page.emit("console", FakeMessage("error", str(i)))
    assert len(probe.collect().console_errors) == 50


def test_axe_failure_is_reported_on_the_visit() -> None:
    page = FakePage(RuntimeError("CSP"))
    visit = PageProbe(page).collect()  # type: ignore[arg-type]
    assert visit.axe is None
    assert visit.axe_error is not None
    assert "CSP" in visit.axe_error


def test_axe_can_be_switched_off_or_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert PageProbe(FakePage(AXE_RESULT), accessibility=False).collect().axe is None  # type: ignore[arg-type]
    monkeypatch.setattr(probe_module, "_axe_script", REAL_AXE_SCRIPT)
    monkeypatch.setitem(sys.modules, "axe_playwright_python.base", None)
    visit = PageProbe(FakePage(AXE_RESULT)).collect()  # type: ignore[arg-type]
    assert visit.axe is None
    assert visit.axe_error is None


class ApiRequest(FakeRequest):
    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(url)
        self.resource_type = "fetch"
        self.headers = headers or {}


def ApiResponse(request: FakeRequest, headers: dict[str, str]) -> FakeResponse:
    return FakeResponse(request, 200, headers)


def test_records_request_ids_trace_context_and_model_calls() -> None:
    page = FakePage(AXE_RESULT)
    probe = PageProbe(page)  # type: ignore[arg-type]
    document = _load(page)
    traced = ApiRequest("https://api.shop.example/cart", {"traceparent": "00-abc-def-01"})
    plain = ApiRequest("https://shop.example/items")
    page.emit("request", traced)
    page.emit("request", plain)
    page.emit("request", ApiRequest("https://tracker.example/collect"))
    page.emit("request", ApiRequest("https://api.openai.com/v1/responses"))
    page.emit("response", ApiResponse(traced, {"X-Request-ID": "r1"}))
    page.emit("response", ApiResponse(plain, {}))
    headers = {"traceresponse": "00-abc-def-01", "Set-Cookie": "sid=abc"}
    visit = probe.collect(FakeResponse(document, 200, headers))  # type: ignore[arg-type]
    assert visit.request_ids == ["traceresponse"]
    assert (visit.api_calls, visit.traced_calls, visit.identified_calls) == (2, 1, 1)
    assert visit.ai_calls == {"api.openai.com": 1}
    assert "00-abc" not in str(visit.to_dict())  # names only, never values

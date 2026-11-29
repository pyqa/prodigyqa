"""Collect a :class:`PageVisit` from a live page, on Playwright or Selenium.

The probe listens to the page from the moment it is created, and starts a
fresh visit on every main-frame navigation. After the page loads, one call to
:meth:`PageProbe.collect` reads the timings, cookies and headers and runs
axe-core, so every NFR check works from the same single page load.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from prodigyqa.ai.providers import provider_of
from prodigyqa.nfr.checks import WCAG_TAGS
from prodigyqa.nfr.visit import (
    CookieInfo,
    PageVisit,
    RequestIssue,
    keep_security_headers,
    redact_url,
    request_ids,
    same_site,
)

if TYPE_CHECKING:
    from playwright.sync_api import ConsoleMessage, Error, Page, Request, Response

_MAX_EVENTS = 50
"""Cap per list, so a page that logs in a loop can't flood the report."""

_TIMINGS_JS = """
() => new Promise((resolve) => {
  const out = {};
  const nav = performance.getEntriesByType('navigation')[0];
  if (nav) {
    out.ttfb_ms = nav.responseStart - nav.startTime;
    out.dom_content_loaded_ms = nav.domContentLoadedEventEnd - nav.startTime;
    if (nav.loadEventEnd > 0) out.load_ms = nav.loadEventEnd - nav.startTime;
    out.transfer_kb = nav.transferSize / 1024;
  }
  const supported = PerformanceObserver.supportedEntryTypes || [];
  let lcp;
  let cls = 0;
  if (supported.includes('largest-contentful-paint')) {
    new PerformanceObserver((list) => {
      const entries = list.getEntries();
      if (entries.length) lcp = entries[entries.length - 1].startTime;
    }).observe({ type: 'largest-contentful-paint', buffered: true });
  }
  if (supported.includes('layout-shift')) {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) if (!entry.hadRecentInput) cls += entry.value;
    }).observe({ type: 'layout-shift', buffered: true });
  }
  setTimeout(() => {
    if (lcp !== undefined) out.lcp_ms = lcp;
    if (supported.includes('layout-shift')) out.cls = cls;
    resolve(out);
  }, 100);
})
"""

_API_TYPES = {"fetch", "xhr"}

_AXE_RUN_JS = "(options) => axe.run(document, options)"


def _axe_script() -> str | None:
    try:
        from axe_playwright_python.base import AXE_SCRIPT
    except ImportError:
        return None
    return str(AXE_SCRIPT)


def _slim(violation: dict[str, Any]) -> dict[str, Any]:
    """Keep what a fix needs. Node HTML is dropped, since it can hold page data."""
    keep = ("id", "impact", "help", "description", "helpUrl")
    slim = {k: violation[k] for k in keep if k in violation}
    slim["nodes"] = [{"target": n.get("target", [])} for n in violation.get("nodes", [])]
    return slim


def _is_document(request: Request, page: Page) -> bool:
    try:
        return request.is_navigation_request() and request.frame == page.main_frame
    except Exception:  # noqa: BLE001 - service-worker requests have no frame
        return False


class EventLog:
    """What happened while one page loaded, from any browser backend.

    The Playwright and Selenium probes turn their browser's events into calls
    on this, so both produce the same :class:`PageVisit`.
    """

    def __init__(self) -> None:
        self.reset("")

    def reset(self, document_url: str) -> None:
        """Start over for a new page, at ``document_url``."""
        self.document_url = document_url
        self.console: list[str] = []
        self.errors: list[str] = []
        self.issues: list[RequestIssue] = []
        self.api_calls = 0
        self.traced_calls = 0
        self.identified_calls = 0
        self.ai_calls: dict[str, int] = {}

    def _own_api(self, url: str, resource_type: str) -> bool:
        if resource_type not in _API_TYPES:
            return False
        page_host = urlsplit(self.document_url).hostname or ""
        return same_site(urlsplit(url).hostname or "", page_host)

    def _add(self, items: list[Any], item: Any) -> None:
        if len(items) < _MAX_EVENTS:
            items.append(item)

    def request(self, url: str, resource_type: str, header_names: Iterable[str]) -> None:
        """A request the page made, other than for the page itself."""
        host = urlsplit(url).hostname or ""
        if provider_of(host) is not None:
            self.ai_calls[host] = self.ai_calls.get(host, 0) + 1
        elif self._own_api(url, resource_type):
            self.api_calls += 1
            if "traceparent" in {k.lower() for k in header_names}:
                self.traced_calls += 1
        if urlsplit(self.document_url).scheme == "https" and urlsplit(url).scheme == "http":
            self._add(self.issues, RequestIssue(redact_url(url), "mixed-content", resource_type))

    def response(self, url: str, status: int, resource_type: str, headers: dict[str, str]) -> None:
        """A response to one of the page's requests, other than the page itself."""
        if self._own_api(url, resource_type) and request_ids(headers):
            self.identified_calls += 1
        if status >= 400:
            self._add(
                self.issues,
                RequestIssue(redact_url(url), "http-error", resource_type, status=status),
            )

    def failed(self, url: str, resource_type: str, detail: str) -> None:
        """A request that got no response."""
        self._add(
            self.issues, RequestIssue(redact_url(url), "failed", resource_type, detail=detail)
        )

    def console_error(self, text: str) -> None:
        """An error the page logged to the console."""
        self._add(self.console, text)

    def page_error(self, text: str) -> None:
        """An uncaught exception in the page."""
        self._add(self.errors, text)

    def visit(self, **fields: Any) -> PageVisit:
        """The visit, from these events and what the probe read from the page."""
        return PageVisit(
            console_errors=list(self.console),
            page_errors=list(self.errors),
            request_issues=list(self.issues),
            api_calls=self.api_calls,
            traced_calls=self.traced_calls,
            identified_calls=self.identified_calls,
            ai_calls=dict(self.ai_calls),
            **fields,
        )


def read_cookies(raw: Iterable[Mapping[str, Any]]) -> list[CookieInfo]:
    """Cookie names and flags, from either backend's cookie dicts. Values are dropped."""
    return [
        CookieInfo(
            name=str(c.get("name", "")),
            secure=bool(c.get("secure", False)),
            http_only=bool(c.get("httpOnly", False)),
            same_site=str(c.get("sameSite", "Lax")),
        )
        for c in raw
    ]


def slim_axe(result: dict[str, Any]) -> dict[str, Any]:
    """Keep what a fix needs from an axe-core result."""
    return {
        "violations": [_slim(v) for v in result.get("violations", [])],
        "passes": [{"id": p.get("id")} for p in result.get("passes", [])],
        "axe_version": result.get("testEngine", {}).get("version", ""),
    }


AXE_OPTIONS = {"runOnly": {"type": "tag", "values": list(WCAG_TAGS)}}


class PageProbe:
    """Record what a page does while it loads.

    Example:
        .. code-block:: python

            probe = PageProbe(page)
            page.goto("https://example.com")
            visit = probe.collect()
    """

    def __init__(self, page: Page, *, accessibility: bool = True) -> None:
        self._page = page
        self._accessibility = accessibility
        self._log = EventLog()
        page.on("request", self._on_request)
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)
        page.on("console", self._on_console)
        page.on("pageerror", self._on_page_error)

    def _on_request(self, request: Request) -> None:
        if _is_document(request, self._page):
            self._log.reset(request.url)
            return
        self._log.request(request.url, request.resource_type, request.headers)

    def _on_response(self, response: Response) -> None:
        request = response.request
        if _is_document(request, self._page):
            return  # the document's own status is reported separately
        self._log.response(response.url, response.status, request.resource_type, response.headers)

    def _on_request_failed(self, request: Request) -> None:
        self._log.failed(request.url, request.resource_type, request.failure or "")

    def _on_console(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self._log.console_error(message.text)

    def _on_page_error(self, error: Error) -> None:
        self._log.page_error(f"{error.name}: {error.message}")

    def collect(self, response: Response | None = None) -> PageVisit:
        """Read everything about the page that just loaded."""
        page = self._page
        headers: dict[str, str] = {}
        ids: list[str] = []
        status: int | None = None
        if response is not None:
            status = response.status
            every = response.all_headers()
            headers = keep_security_headers(every)
            ids = request_ids(every)
        timings = {k: float(v) for k, v in page.evaluate(_TIMINGS_JS).items()}
        axe, axe_error = self._run_axe()  # after the timings, so it can't skew them
        return self._log.visit(
            url=redact_url(self._log.document_url or page.url),
            final_url=redact_url(page.url),
            status=status,
            headers=headers,
            cookies=read_cookies(page.context.cookies([page.url])),
            timings=timings,
            axe=axe,
            axe_error=axe_error,
            request_ids=ids,
        )

    def _run_axe(self) -> tuple[dict[str, Any] | None, str | None]:
        if not self._accessibility:
            return None, None
        script = _axe_script()
        if script is None:
            return None, None
        try:
            self._page.evaluate(script)
            result = self._page.evaluate(_AXE_RUN_JS, AXE_OPTIONS)
        except Exception as exc:  # noqa: BLE001 - reported on the accessibility check
            return None, f"axe-core could not run on this page: {exc}"
        return slim_axe(result), None


BIDI_HINT = (
    "The NFR checks on Selenium need WebDriver BiDi: Selenium 4.54 or later with Chrome, "
    "Edge or Firefox, and on a Selenium Grid, a recent Grid 4 release, which passes BiDi on."
)


class BiDiUnavailableError(RuntimeError):
    """The Selenium session has no WebDriver BiDi, so the probe can't see the page's events."""


def _field(payload: Any, name: str) -> Any:
    """A field of a BiDi event, which Selenium gives as a dataclass, or a dict when it can't."""
    if isinstance(payload, Mapping):
        if name in payload:
            return payload[name]
        head, *rest = name.split("_")
        return payload.get(head + "".join(p.title() for p in rest))
    return getattr(payload, name, None)


def bidi_headers(raw: Any) -> dict[str, str]:
    """BiDi's ``[{name, value: {type, value}}]`` headers as a plain dict, lower-cased names."""
    headers: dict[str, str] = {}
    for header in raw or []:
        name = _field(header, "name")
        value = _field(header, "value")
        text = _field(value, "value") if isinstance(value, Mapping) else value
        if name:
            headers[str(name).lower()] = "" if text is None else str(text)
    return headers


def bidi_resource_type(request: Mapping[str, Any]) -> str:
    """The BiDi request's kind, in the words Playwright uses: ``xhr``, ``fetch``, ``script``."""
    initiator = str(request.get("initiatorType") or "")
    if initiator == "xmlhttprequest":
        return "xhr"
    if initiator == "fetch":
        return "fetch"
    return str(request.get("destination") or initiator or "other")


class SeleniumProbe:
    """Record what a page does while it loads, on Selenium, through WebDriver BiDi.

    It gives the same :class:`PageVisit` as :class:`PageProbe`, so the NFR
    checks don't know which backend loaded the page.
    """

    def __init__(self, driver: Any, *, accessibility: bool = True) -> None:
        self._driver = driver
        self._accessibility = accessibility
        self._log = EventLog()
        self._status: int | None = None
        self._headers: dict[str, str] = {}
        try:
            self._context = str(driver.current_window_handle)
            network = driver.network
            network.add_event_handler("before_request_sent", self._on_request)
            network.add_event_handler("response_completed", self._on_response)
            network.add_event_handler("fetch_error", self._on_failed)
            script = driver.script
            script.add_console_message_handler(self._on_console)
            script.add_javascript_error_handler(self._on_error)
        except Exception as exc:  # every way BiDi can be missing ends here
            raise BiDiUnavailableError(BIDI_HINT) from exc

    def _top_document(self, event: Any) -> bool:
        request = _field(event, "request") or {}
        return (
            _field(event, "navigation") is not None
            and str(_field(event, "context")) == self._context
            and request.get("destination", "document") in ("document", "")
        )

    def _on_request(self, event: Any) -> None:
        request = _field(event, "request") or {}
        url = str(request.get("url", ""))
        if self._top_document(event):
            self._log.reset(url)
            self._status, self._headers = None, {}
            return
        names = bidi_headers(request.get("headers")).keys()
        self._log.request(url, bidi_resource_type(request), names)

    def _on_response(self, event: Any) -> None:
        request = _field(event, "request") or {}
        response = _field(event, "response") or {}
        headers = bidi_headers(response.get("headers"))
        status = int(response.get("status") or 0)
        if self._top_document(event):
            self._status, self._headers = status, headers
            return
        self._log.response(
            str(response.get("url") or request.get("url", "")),
            status,
            bidi_resource_type(request),
            headers,
        )

    def _on_failed(self, event: Any) -> None:
        request = _field(event, "request") or {}
        detail = str(_field(event, "error_text") or "")
        self._log.failed(str(request.get("url", "")), bidi_resource_type(request), detail)

    def _on_console(self, entry: Any) -> None:
        if str(_field(entry, "level")) == "error":
            self._log.console_error(str(_field(entry, "text") or ""))

    def _on_error(self, entry: Any) -> None:
        self._log.page_error(str(_field(entry, "text") or ""))

    def collect(self) -> PageVisit:
        """Read everything about the page that just loaded."""
        driver = self._driver
        current = str(driver.current_url)
        raw = driver.execute_script(f"return ({_TIMINGS_JS})()") or {}
        timings = {k: float(v) for k, v in raw.items()}
        axe, axe_error = self._run_axe()  # after the timings, so it can't skew them
        return self._log.visit(
            url=redact_url(self._log.document_url or current),
            final_url=redact_url(current),
            status=self._status,
            headers=keep_security_headers(self._headers),
            cookies=read_cookies(driver.get_cookies()),
            timings=timings,
            axe=axe,
            axe_error=axe_error,
            request_ids=request_ids(self._headers),
        )

    def _run_axe(self) -> tuple[dict[str, Any] | None, str | None]:
        if not self._accessibility:
            return None, None
        script = _axe_script()
        if script is None:
            return None, None
        try:
            self._driver.execute_script(script)
            result = self._driver.execute_script(
                "return axe.run(document, arguments[0])", AXE_OPTIONS
            )
        except Exception as exc:  # noqa: BLE001 - reported on the accessibility check
            return None, f"axe-core could not run on this page: {exc}"
        if not isinstance(result, dict):
            return None, "axe-core ran but returned no result on this page."
        return slim_axe(result), None

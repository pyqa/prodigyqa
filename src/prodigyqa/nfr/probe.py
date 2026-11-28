"""Collect a :class:`PageVisit` from a live Playwright page.

The probe listens to the page from the moment it is created, and starts a
fresh visit on every main-frame navigation. After the page loads, one call to
:meth:`PageProbe.collect` reads the timings, cookies and headers and runs
axe-core, so every NFR check works from the same single page load.
"""

from __future__ import annotations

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
        self._reset()
        page.on("request", self._on_request)
        page.on("response", self._on_response)
        page.on("requestfailed", self._on_request_failed)
        page.on("console", self._on_console)
        page.on("pageerror", self._on_page_error)

    def _reset(self) -> None:
        self._console: list[str] = []
        self._errors: list[str] = []
        self._issues: list[RequestIssue] = []
        self._document_url = ""
        self._api_calls = 0
        self._traced_calls = 0
        self._identified_calls = 0
        self._ai_calls: dict[str, int] = {}

    def _own_api(self, request: Request) -> bool:
        if request.resource_type not in _API_TYPES:
            return False
        page_host = urlsplit(self._document_url).hostname or ""
        return same_site(urlsplit(request.url).hostname or "", page_host)

    def _add(self, items: list[Any], item: Any) -> None:
        if len(items) < _MAX_EVENTS:
            items.append(item)

    def _on_request(self, request: Request) -> None:
        if _is_document(request, self._page):
            self._reset()
            self._document_url = request.url
            return
        host = urlsplit(request.url).hostname or ""
        if provider_of(host) is not None:
            self._ai_calls[host] = self._ai_calls.get(host, 0) + 1
        elif self._own_api(request):
            self._api_calls += 1
            if "traceparent" in {k.lower() for k in request.headers}:
                self._traced_calls += 1
        if (
            urlsplit(self._document_url).scheme == "https"
            and urlsplit(request.url).scheme == "http"
        ):
            self._add(
                self._issues,
                RequestIssue(redact_url(request.url), "mixed-content", request.resource_type),
            )

    def _on_response(self, response: Response) -> None:
        if self._own_api(response.request) and request_ids(response.headers):
            self._identified_calls += 1
        if response.status >= 400:
            request = response.request
            if _is_document(request, self._page):
                return  # the document's own status is reported separately
            self._add(
                self._issues,
                RequestIssue(
                    redact_url(response.url),
                    "http-error",
                    request.resource_type,
                    status=response.status,
                ),
            )

    def _on_request_failed(self, request: Request) -> None:
        self._add(
            self._issues,
            RequestIssue(
                redact_url(request.url),
                "failed",
                request.resource_type,
                detail=request.failure or "",
            ),
        )

    def _on_console(self, message: ConsoleMessage) -> None:
        if message.type == "error":
            self._add(self._console, message.text)

    def _on_page_error(self, error: Error) -> None:
        self._add(self._errors, f"{error.name}: {error.message}")

    def collect(self, response: Response | None = None) -> PageVisit:
        """Read everything about the page that just loaded."""
        page = self._page
        url = redact_url(self._document_url or page.url)
        headers: dict[str, str] = {}
        ids: list[str] = []
        status: int | None = None
        if response is not None:
            status = response.status
            every = response.all_headers()
            headers = keep_security_headers(every)
            ids = request_ids(every)
        timings = {k: float(v) for k, v in page.evaluate(_TIMINGS_JS).items()}
        cookies = [
            CookieInfo(
                name=str(c.get("name", "")),
                secure=bool(c.get("secure", False)),
                http_only=bool(c.get("httpOnly", False)),
                same_site=str(c.get("sameSite", "Lax")),
            )
            for c in page.context.cookies([page.url])
        ]
        axe, axe_error = self._run_axe()
        return PageVisit(
            url=url,
            final_url=redact_url(page.url),
            status=status,
            headers=headers,
            cookies=cookies,
            timings=timings,
            console_errors=list(self._console),
            page_errors=list(self._errors),
            request_issues=list(self._issues),
            axe=axe,
            axe_error=axe_error,
            request_ids=ids,
            api_calls=self._api_calls,
            traced_calls=self._traced_calls,
            identified_calls=self._identified_calls,
            ai_calls=dict(self._ai_calls),
        )

    def _run_axe(self) -> tuple[dict[str, Any] | None, str | None]:
        if not self._accessibility:
            return None, None
        script = _axe_script()
        if script is None:
            return None, None
        options = {"runOnly": {"type": "tag", "values": list(WCAG_TAGS)}}
        try:
            self._page.evaluate(script)
            result = self._page.evaluate(_AXE_RUN_JS, options)
        except Exception as exc:  # noqa: BLE001 - reported on the accessibility check
            return None, f"axe-core could not run on this page: {exc}"
        return {
            "violations": [_slim(v) for v in result.get("violations", [])],
            "passes": [{"id": p.get("id")} for p in result.get("passes", [])],
            "axe_version": result.get("testEngine", {}).get("version", ""),
        }, None

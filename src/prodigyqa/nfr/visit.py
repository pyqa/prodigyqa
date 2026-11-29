"""What one page load tells us, recorded without secrets."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

SECURITY_HEADERS = (
    "content-security-policy",
    "content-security-policy-report-only",
    "strict-transport-security",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "permissions-policy",
    "cross-origin-opener-policy",
    "cross-origin-resource-policy",
    "cross-origin-embedder-policy",
    "server",
    "x-powered-by",
    "content-type",
)
"""The only response headers we keep. Anything else, cookies and tokens
included, never reaches the report."""


REQUEST_ID_HEADERS = (
    "traceresponse",
    "x-request-id",
    "x-correlation-id",
    "request-id",
    "x-trace-id",
    "x-b3-traceid",
    "x-amzn-trace-id",
    "x-amzn-requestid",
    "x-cloud-trace-context",
    "x-ms-request-id",
    "x-azure-ref",
    "x-vercel-id",
    "fly-request-id",
    "cf-ray",
)
"""Response headers that name the request in someone's logs or traces. Only
their names are recorded, never their values."""


def request_ids(headers: dict[str, str]) -> list[str]:
    """The names of the :data:`REQUEST_ID_HEADERS` in ``headers``."""
    present = {k.lower() for k in headers}
    return [name for name in REQUEST_ID_HEADERS if name in present]


def same_site(host: str, other: str) -> bool:
    """Whether two hosts belong to one site: ``api.shop.example`` and ``www.shop.example``.

    Compares the last two labels (three under a short second-level suffix such
    as ``co.uk``). Good enough to tell your own API from a third party's.
    """

    def site(name: str) -> str:
        labels = name.lower().rstrip(".").split(".")
        if all(label.isdigit() for label in labels) or len(labels) < 3:
            return ".".join(labels)
        keep = 3 if len(labels[-1]) == 2 and len(labels[-2]) <= 3 else 2
        return ".".join(labels[-keep:])

    return bool(host) and site(host) == site(other)


def redact_url(url: str) -> str:
    """Drop the query string and fragment, which often carry tokens."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def keep_security_headers(headers: dict[str, str]) -> dict[str, str]:
    """Return only :data:`SECURITY_HEADERS`, with lower-case names."""
    lowered = {k.lower(): v for k, v in headers.items()}
    return {k: lowered[k] for k in SECURITY_HEADERS if k in lowered}


@dataclass(frozen=True, slots=True)
class CookieInfo:
    """A cookie's name and flags. Its value is never recorded."""

    name: str
    secure: bool
    http_only: bool
    same_site: str = "Lax"


@dataclass(frozen=True, slots=True)
class RequestIssue:
    """A request that failed or returned an error, with its URL redacted."""

    url: str
    kind: str
    """``"failed"`` (network error), ``"http-error"`` or ``"mixed-content"``."""
    resource_type: str = "other"
    status: int | None = None
    detail: str = ""


@dataclass(slots=True)
class PageVisit:
    """Everything the NFR checks need from one page load."""

    url: str
    final_url: str = ""
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    cookies: list[CookieInfo] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    request_issues: list[RequestIssue] = field(default_factory=list)
    axe: dict[str, Any] | None = None
    axe_error: str | None = None
    request_ids: list[str] = field(default_factory=list)
    """Names of the request id headers on the page's own response."""
    api_calls: int = 0
    """Requests the page made with fetch or XHR to its own site."""
    traced_calls: int = 0
    """Of those, the ones that sent a W3C ``traceparent`` header."""
    identified_calls: int = 0
    """Of those, the ones whose response carried a request id header."""
    ai_calls: dict[str, int] = field(default_factory=dict)
    """Calls the page made from the browser to model APIs, by host."""

    @property
    def is_https(self) -> bool:
        """Whether the page was finally served over HTTPS."""
        return urlsplit(self.final_url or self.url).scheme == "https"

    @property
    def is_local(self) -> bool:
        """Whether the page is on this machine, where HTTPS rules don't apply."""
        host = urlsplit(self.final_url or self.url).hostname or ""
        return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".localhost")

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dict for evidence."""
        return asdict(self)

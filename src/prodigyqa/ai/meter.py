"""Meter the calls tests make to model APIs, through httpx and requests.

The official SDKs for OpenAI, Anthropic, Google and most others send through
httpx, so wrapping ``httpx.Client.send`` (and the async and ``requests``
equivalents) sees every call without the test doing anything. Only the host,
the model, the token counts and a fingerprint of the request are kept: never
prompts, answers or keys.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

from prodigyqa.ai.providers import parse_usage, provider_of


@dataclass(frozen=True, slots=True)
class AICall:
    """One successful call to a model API.

    Attributes:
        provider: Who served it, like ``"openai"``.
        model: The model the response names, or ``""``.
        input_tokens: Tokens read, or None when the response didn't say (streamed).
        output_tokens: Tokens written, or None when the response didn't say.
        fingerprint: A hash of the request, to spot the same call made twice.
    """

    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    fingerprint: str

    @property
    def metered(self) -> bool:
        """Whether the provider reported the tokens."""
        return self.input_tokens is not None

    @property
    def tokens(self) -> int:
        """Input and output tokens together (0 when not metered)."""
        return (self.input_tokens or 0) + (self.output_tokens or 0)

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AICall:
        """The inverse of :meth:`to_dict`."""
        return cls(**data)


class _State:
    lock = threading.Lock()
    calls: list[AICall] | None = None
    hosts: frozenset[str] = frozenset()
    installed = False


def _fingerprint(method: str, url: str, body: bytes | None) -> str:
    parts = urlsplit(url)  # the query can hold a key, so leave it out
    digest = hashlib.sha256(f"{method.upper()} {parts.netloc}{parts.path}\n".encode())
    digest.update(body or b"")
    return digest.hexdigest()[:16]


def observe(
    method: str,
    url: str,
    request_body: bytes | None,
    status: int,
    content: bytes | None,
) -> None:
    """Record one finished request, if it went to a model API and a test is metering."""
    if _State.calls is None or status >= 400:
        return
    provider = provider_of(urlsplit(url).hostname, _State.hosts)
    if provider is None:
        return
    usage = None
    if content:
        try:
            usage = parse_usage(json.loads(content))
        except (ValueError, UnicodeDecodeError):
            usage = None  # a stream or not JSON
    call = AICall(
        provider,
        usage.model if usage else "",
        usage.input_tokens if usage else None,
        usage.output_tokens if usage else None,
        _fingerprint(method, url, request_body),
    )
    with _State.lock:
        if _State.calls is not None:
            _State.calls.append(call)


@contextmanager
def recording() -> Iterator[list[AICall]]:
    """Collect the model API calls made inside the block, from any thread."""
    calls: list[AICall] = []
    with _State.lock:
        previous, _State.calls = _State.calls, calls
    try:
        yield calls
    finally:
        with _State.lock:
            _State.calls = previous


def _bytes(value: Any) -> bytes | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.encode()
    if isinstance(value, bytes | bytearray):
        return bytes(value)
    return None  # a generator or file: not hashed


def _patch_httpx() -> None:
    try:
        import httpx
    except ImportError:
        return

    def body_of(request: Any) -> bytes | None:
        try:
            return bytes(request.content)
        except httpx.RequestNotRead:
            return None

    def content_of(response: Any) -> bytes | None:
        try:
            return bytes(response.content)
        except httpx.ResponseNotRead:
            return None  # streamed: reading it here would take it from the caller

    sync_send = httpx.Client.send
    async_send = httpx.AsyncClient.send

    def send(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        response = sync_send(self, request, *args, **kwargs)
        observe(
            request.method,
            str(request.url),
            body_of(request),
            response.status_code,
            content_of(response),
        )
        return response

    async def asend(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        response = await async_send(self, request, *args, **kwargs)
        observe(
            request.method,
            str(request.url),
            body_of(request),
            response.status_code,
            content_of(response),
        )
        return response

    httpx.Client.send = send  # type: ignore[method-assign]
    httpx.AsyncClient.send = asend  # type: ignore[method-assign]


def _patch_requests() -> None:
    try:
        import requests
    except ImportError:
        return
    original = requests.Session.send

    def send(self: Any, request: Any, **kwargs: Any) -> Any:
        response = original(self, request, **kwargs)
        content = None if kwargs.get("stream") else response.content
        observe(
            request.method or "GET",
            request.url or "",
            _bytes(request.body),
            response.status_code,
            content,
        )
        return response

    requests.Session.send = send  # type: ignore[method-assign]


def install(hosts: tuple[str, ...] = ()) -> None:
    """Start watching httpx and requests. Safe to call more than once."""
    _State.hosts = frozenset(h.lower() for h in hosts)
    if _State.installed:
        return
    _State.installed = True
    _patch_httpx()
    _patch_requests()

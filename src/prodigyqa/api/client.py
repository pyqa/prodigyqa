"""Hand-written API tests: the ``api`` fixture, on httpx, checked against your spec.

.. code-block:: python

    def test_item(api):
        item = api.get("/items/7").expect_status(200).json()
        assert item["name"] == "item 7"

Every call is timed. When ``[tool.prodigyqa.api]`` names an OpenAPI spec, every
response is also checked against it: a status code the operation doesn't
document, or a JSON body that breaks the documented schema, fails the test at
the call, with the operation and the reason. The test then gets two checks in
the report: ``api-contract`` and ``api-latency``.

The fixture uses the same settings as fuzzing (ADR 0014): ``base_url`` or an
in-process ``app``, and ``headers`` with ``${NAME}`` read from the environment,
so a token is never in the config or the report. See ADR 0022.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

from prodigyqa.results import (
    Category,
    CheckResult,
    Evidence,
    Finding,
    JSONValue,
    Severity,
    Status,
)

if TYPE_CHECKING:
    import httpx

    from prodigyqa.config import APIConfig

INSTALL_HINT = "The api fixture needs the api extra: pip install 'prodigyqa[api]'"
CONTRACT = "api-contract"
LATENCY = "api-latency"
_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_MAX_CALLS_SHOWN = 50
_JSON = re.compile(r"^application/(?:[\w.+-]+\+)?json$")


class APIError(Exception):
    """The api fixture can't be set up: a missing variable, a spec that won't load."""


class ContractError(AssertionError):
    """A response that breaks the spec. It fails the test like a failed ``assert``."""


def expand(headers: Sequence[tuple[str, str]], env: Mapping[str, str]) -> dict[str, str]:
    """Headers with each ``${NAME}`` replaced from ``env``.

    Raises:
        APIError: When a variable is not set, naming every missing one.
    """
    missing = sorted({n for _, v in headers for n in _PLACEHOLDER.findall(v) if not env.get(n)})
    if missing:
        names = ", ".join(missing)
        msg = (
            f"The api headers use {names}, which your environment doesn't set. "
            "Set them before the run, for example in your CI secrets."
        )
        raise APIError(msg)
    return {k: _PLACEHOLDER.sub(lambda m: env[m[1]], v) for k, v in headers}


# --- The spec -----------------------------------------------------------------


def _nullable(node: Any) -> Any:
    """OpenAPI 3.0's ``nullable: true`` as JSON Schema: ``null`` added to ``type``."""
    if isinstance(node, list):
        return [_nullable(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {k: _nullable(v) for k, v in node.items() if k != "nullable"}
    if node.get("nullable") is True:
        kind = out.get("type")
        if isinstance(kind, str):
            out["type"] = [kind, "null"]
        elif isinstance(kind, list) and "null" not in kind:
            out["type"] = [*kind, "null"]
        elif "type" not in out:
            out = {"anyOf": [out, {"type": "null"}]}
    return out


@dataclass(frozen=True, slots=True)
class Operation:
    """One operation of the spec: a method on a path template."""

    method: str
    template: str
    pattern: re.Pattern[str]
    responses: Mapping[str, Any]
    literal: int
    """Fixed characters in the template, so ``/items/new`` wins over ``/items/{id}``."""

    @property
    def label(self) -> str:
        """The operation as ``GET /items/{id}``."""
        return f"{self.method} {self.template}"


@dataclass(slots=True)
class Spec:
    """An OpenAPI spec, ready to check responses against."""

    document: Mapping[str, Any]
    operations: list[Operation] = field(default_factory=list)
    _validators: dict[tuple[str, str, str], Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, document: Mapping[str, Any]) -> Self:
        """Read the operations out of an OpenAPI 3.x document.

        Raises:
            APIError: When the document is not OpenAPI 3.
        """
        version = str(document.get("openapi", ""))
        if not version.startswith("3."):
            msg = "The api fixture checks responses against OpenAPI 3 specs only."
            raise APIError(msg)
        spec = cls(document)
        paths = document.get("paths") or {}
        for template, item in paths.items():
            if not isinstance(item, dict):
                continue
            regex = re.sub(r"\\\{[^/}]+\\\}", "[^/]+", re.escape(template.rstrip("/") or "/"))
            literal = len(re.sub(r"\{[^/}]+\}", "", template))
            for method, op in item.items():
                if method.upper() in _METHODS and isinstance(op, dict):
                    spec.operations.append(
                        Operation(
                            method.upper(),
                            template,
                            re.compile(f"^{regex}/?$"),
                            op.get("responses") or {},
                            literal,
                        )
                    )
        spec.operations.sort(key=lambda o: -o.literal)
        return spec

    @property
    def is_30(self) -> bool:
        """Whether the spec is OpenAPI 3.0, whose schemas are close to JSON Schema draft 4."""
        return str(self.document.get("openapi", "")).startswith("3.0")

    def operation(self, method: str, path: str, *, prefix: str = "") -> Operation | None:
        """The operation a request went to, or None when the spec has no such operation."""
        if prefix and path.startswith(prefix):
            path = path[len(prefix) :] or "/"
        for op in self.operations:
            if op.method == method.upper() and op.pattern.match(path):
                return op
        return None

    def check(self, op: Operation, status: int, content_type: str, body: bytes) -> list[str]:
        """What is wrong with a response to ``op``, in plain words. Empty when nothing is."""
        documented = op.responses
        key = next(
            (
                k
                for k in (str(status), f"{str(status)[0]}XX", f"{str(status)[0]}xx")
                if k in documented
            ),
            "default" if "default" in documented else None,
        )
        if key is None:
            listed = ", ".join(sorted(documented)) or "none"
            return [f"status {status} is not documented (documented: {listed})"]
        response = documented[key] or {}
        response = self._resolve(response)
        content = response.get("content") or {}
        media = content_type.split(";")[0].strip().lower()
        schema_holder = content.get(media)
        if schema_holder is None and _JSON.match(media):
            schema_holder = next((v for k, v in content.items() if _JSON.match(k.lower())), None)
        if not content or not media:
            return []
        if schema_holder is None:
            listed = ", ".join(sorted(content))
            return [f"content type {media} is not documented for {status} (documented: {listed})"]
        schema = (schema_holder or {}).get("schema")
        if schema is None or not _JSON.match(media):
            return []
        try:
            instance = json.loads(body) if body else None
        except ValueError:
            return [f"the body is not valid JSON, though the spec says {media}"]
        validator = self._validator(op, key, media, schema)
        return [
            f"{_where(list(error.instance_path))}: {error.message}"
            for error in validator.iter_errors(instance)
        ][:10]

    def _resolve(self, node: Any) -> Any:
        """Follow a local ``$ref`` such as ``#/components/responses/NotFound``."""
        seen = 0
        while isinstance(node, dict) and isinstance(node.get("$ref"), str) and seen < 20:
            ref = node["$ref"]
            if not ref.startswith("#/"):
                return node
            target: Any = self.document
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part, {}) if isinstance(target, dict) else {}
            node, seen = target, seen + 1
        return node

    def _validator(self, op: Operation, key: str, media: str, schema: Any) -> Any:
        cache_key = (op.label, key, media)
        if cache_key not in self._validators:
            import jsonschema_rs

            root = {**schema, "components": self.document.get("components") or {}}
            if self.is_30:
                root = _nullable(root)
                self._validators[cache_key] = jsonschema_rs.Draft4Validator(root)
            else:
                self._validators[cache_key] = jsonschema_rs.Draft202012Validator(root)
        return self._validators[cache_key]


_METHODS = {"GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE"}


def _where(path: list[Any]) -> str:
    return "body" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in path)


def read_document(text: str, name: str) -> Mapping[str, Any]:
    """A spec's text as a mapping: JSON, or YAML when PyYAML is installed.

    Raises:
        APIError: When it can't be read.
    """
    try:
        data: Any = json.loads(text)
    except ValueError:
        try:
            import yaml
        except ImportError:
            msg = f"{name} is not JSON, and reading YAML needs PyYAML: pip install pyyaml"
            raise APIError(msg) from None
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            msg = f"{name} is neither valid JSON nor YAML: {exc}"
            raise APIError(msg) from exc
    if not isinstance(data, dict):
        msg = f"{name} is not an OpenAPI document."
        raise APIError(msg)
    return data


# --- The client ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Call:
    """One request a test made: what was asked, what came back, how long it took."""

    method: str
    url: str
    status: int
    ms: float
    operation: str = ""
    problems: tuple[str, ...] = ()


class Response:
    """An httpx response with assertions that say what went wrong.

    ``raw`` is the :class:`httpx.Response` itself, for anything not covered here.
    Each ``expect_*`` returns the response, so they chain.
    """

    def __init__(self, raw: httpx.Response, ms: float) -> None:
        self.raw = raw
        self.ms = ms

    @property
    def status(self) -> int:
        """The status code."""
        return self.raw.status_code

    @property
    def headers(self) -> httpx.Headers:
        """The response headers."""
        return self.raw.headers

    @property
    def text(self) -> str:
        """The body as text."""
        return self.raw.text

    def json(self) -> Any:
        """The body as JSON."""
        return self.raw.json()

    def _where(self) -> str:
        return f"{self.raw.request.method} {self.raw.request.url.path}"

    def expect_status(self, *codes: int) -> Self:
        """Fail unless the status is one of ``codes``."""
        if self.status not in codes:
            wanted = " or ".join(map(str, codes))
            msg = (
                f"{self._where()} answered {self.status}, expected {wanted}. "
                f"Body: {self.text[:300]}"
            )
            raise AssertionError(msg)
        return self

    def expect_json(self, expected: Any = None, /, **fields: Any) -> Self:
        """Fail unless the JSON body contains ``expected`` (or the given fields).

        Objects match when every expected key matches, so extra keys in the body
        are fine. Lists and values must match exactly.
        """
        want = fields if expected is None else expected
        try:
            body = self.json()
        except ValueError:
            msg = f"{self._where()} returned no JSON. Body: {self.text[:300]}"
            raise AssertionError(msg) from None
        problems = list(_mismatches(want, body, "body"))
        if problems:
            msg = f"{self._where()}: " + "; ".join(problems[:10])
            raise AssertionError(msg)
        return self

    def expect_schema(self, schema: Mapping[str, Any]) -> Self:
        """Fail unless the JSON body is valid against a JSON Schema (draft 2020-12)."""
        import jsonschema_rs

        errors = [
            f"{_where(list(e.instance_path))}: {e.message}"
            for e in jsonschema_rs.Draft202012Validator(dict(schema)).iter_errors(self.json())
        ]
        if errors:
            msg = f"{self._where()}: " + "; ".join(errors[:10])
            raise AssertionError(msg)
        return self

    def expect_faster_than(self, ms: float) -> Self:
        """Fail unless the call took less than ``ms`` milliseconds."""
        if self.ms >= ms:
            msg = f"{self._where()} took {self.ms:.0f} ms, expected under {ms:g} ms."
            raise AssertionError(msg)
        return self

    def __repr__(self) -> str:
        return f"<Response {self._where()} {self.status} in {self.ms:.0f} ms>"


def _mismatches(want: Any, got: Any, where: str) -> Iterator[str]:
    if isinstance(want, dict):
        if not isinstance(got, dict):
            yield f"{where} is {type(got).__name__}, expected an object"
            return
        for key, value in want.items():
            if key not in got:
                yield f"{where}.{key} is missing"
            else:
                yield from _mismatches(value, got[key], f"{where}.{key}")
    elif want != got:
        yield f"{where} is {got!r}, expected {want!r}"


def load_app(target: str, base: Path) -> Any:
    """Import ``module:attribute`` from the project folder.

    Raises:
        APIError: When it can't be imported.
    """
    module_name, _, attribute = target.partition(":")
    import sys

    folder = str(base)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    try:
        app = import_module(module_name)
        for part in (attribute or "app").split("."):
            app = getattr(app, part)
    except (ImportError, AttributeError) as exc:
        msg = f"Couldn't import the app {target}: {exc}"
        raise APIError(msg) from exc
    return app


def _is_asgi(app: Any) -> bool:
    call = app if inspect.isfunction(app) else getattr(app, "__call__", None)  # noqa: B004
    return inspect.iscoroutinefunction(call)


class API:
    """The ``api`` fixture: an httpx client that times every call and checks it against the spec.

    Call it with a path (``api.get("/items/7")``) to reach ``base_url`` or the
    in-process ``app``, or with a full URL to reach anywhere. Keyword arguments
    go to httpx: ``json=``, ``params=``, ``headers=``, ``timeout=`` and so on.
    """

    def __init__(
        self,
        settings: APIConfig,
        *,
        base: Path,
        env: Mapping[str, str] | None = None,
        spec: Spec | bool | None = True,
        check_responses: bool = True,
    ) -> None:
        try:
            import httpx
        except ImportError:  # pragma: no cover - the api extra brings httpx
            raise APIError(INSTALL_HINT) from None
        environment = dict(os.environ if env is None else env)
        headers = expand(settings.headers, environment)
        self._portal: Any = None
        self._portal_cm: Any = None
        transport: Any = None
        base_url = settings.base_url
        if settings.app:
            app = load_app(settings.app, base)
            base_url = base_url or "http://app.test"
            if _is_asgi(app):
                import anyio.from_thread

                self._portal_cm = anyio.from_thread.start_blocking_portal()
                self._portal = self._portal_cm.__enter__()
                self._async = httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url=base_url, headers=headers
                )
            else:
                transport = httpx.WSGITransport(app=app)
        self._client = httpx.Client(
            transport=transport, base_url=base_url, headers=headers, follow_redirects=False
        )
        self._prefix = httpx.URL(base_url).path.rstrip("/") if base_url else ""
        self.calls: list[Call] = []
        self.check_responses = check_responses
        self.spec: Spec | None = None
        if spec is True:
            self.spec = self._load_spec(settings, base)
        elif isinstance(spec, Spec):
            self.spec = spec

    # Requests -----------------------------------------------------------

    def request(self, method: str, url: str, **kwargs: Any) -> Response:
        """Send a request and check its response against the spec."""
        started = time.perf_counter()
        if self._portal is not None:
            raw = self._portal.call(lambda: self._async.request(method, url, **kwargs))
        else:
            raw = self._client.request(method, url, **kwargs)
        raw.read()
        ms = (time.perf_counter() - started) * 1000
        response = Response(raw, ms)
        op_label = ""
        problems: tuple[str, ...] = ()
        if self.spec is not None and self.check_responses:
            op = self.spec.operation(method, raw.request.url.path, prefix=self._prefix)
            if op is not None:
                op_label = op.label
                problems = tuple(
                    self.spec.check(
                        op, raw.status_code, raw.headers.get("content-type", ""), raw.content
                    )
                )
        self.calls.append(
            Call(
                method.upper(), _safe_url(raw.request.url), raw.status_code, ms, op_label, problems
            )
        )
        if problems:
            msg = f"{op_label} answered {raw.status_code}, which breaks the spec: " + "; ".join(
                problems
            )
            raise ContractError(msg)
        return response

    def get(self, url: str, **kwargs: Any) -> Response:
        """Send a GET request. See :meth:`request`."""
        return self.request("GET", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> Response:
        """Send a HEAD request. See :meth:`request`."""
        return self.request("HEAD", url, **kwargs)

    def options(self, url: str, **kwargs: Any) -> Response:
        """Send a OPTIONS request. See :meth:`request`."""
        return self.request("OPTIONS", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Response:
        """Send a POST request. See :meth:`request`."""
        return self.request("POST", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> Response:
        """Send a PUT request. See :meth:`request`."""
        return self.request("PUT", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> Response:
        """Send a PATCH request. See :meth:`request`."""
        return self.request("PATCH", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> Response:
        """Send a DELETE request. See :meth:`request`."""
        return self.request("DELETE", url, **kwargs)

    # Sharing a login with the browser -------------------------------------

    def login_from(self, ui: Any) -> Self:
        """Use the browser's cookies: sign in once in ``ui``, then call the API as that user."""
        page = getattr(ui, "page", ui)
        if hasattr(page, "get_cookies"):  # a Selenium WebDriver
            cookies = [(c["name"], c["value"], c.get("domain", "")) for c in page.get_cookies()]
        else:
            cookies = [(c["name"], c["value"], c.get("domain", "")) for c in page.context.cookies()]
        jar = self._async.cookies if self._portal is not None else self._client.cookies
        for name, value, domain in cookies:
            jar.set(name, value, domain=domain.lstrip("."))
        return self

    # The spec -----------------------------------------------------------

    def _load_spec(self, settings: APIConfig, base: Path) -> Spec | None:
        source = next((s for s in settings.specs if not s.endswith((".graphql", ".gql"))), "")
        if not source:
            return None
        if source.startswith(("http://", "https://")) or (settings.app and source.startswith("/")):
            try:
                raw = self.get(source)
            except Exception as exc:
                msg = f"The spec {source} didn't load: {exc}"
                raise APIError(msg) from exc
            finally:
                self.calls.clear()
            if raw.status != 200:
                msg = f"The spec {source} didn't load: it answered {raw.status}."
                raise APIError(msg)
            document = read_document(raw.text, source)
        else:
            path = base / source
            try:
                document = read_document(path.read_text(encoding="utf-8"), source)
            except OSError as exc:
                msg = f"The spec {path} can't be read: {exc.strerror}."
                raise APIError(msg) from exc
        return Spec.parse(document)

    # Results ------------------------------------------------------------

    def checks(self, target: str, *, slow_ms: float) -> list[CheckResult]:
        """The ``api-contract`` and ``api-latency`` checks for the calls made so far."""
        if not self.calls:
            return []
        shown: list[JSONValue] = [
            {
                "method": c.method,
                "url": c.url,
                "status": c.status,
                "ms": round(c.ms, 1),
                "operation": c.operation,
            }
            for c in self.calls[:_MAX_CALLS_SHOWN]
        ]
        evidence = [Evidence("api-calls", "API calls", data=shown)]
        results: list[CheckResult] = []
        if self.spec is not None and self.check_responses:
            broken = [c for c in self.calls if c.problems]
            unknown = sorted({f"{c.method} {c.url}" for c in self.calls if not c.operation})
            findings = [
                Finding(
                    "breaks-spec",
                    f"{c.operation} answered {c.status}: {'; '.join(c.problems)}",
                    Severity.SERIOUS,
                    hint="Fix the API, or the spec if it is the spec that is wrong.",
                    where=c.url,
                )
                for c in broken
            ] + [
                Finding(
                    "not-in-spec",
                    f"{call} is not an operation in the spec, so it wasn't checked.",
                    Severity.MINOR,
                    hint="Document it in the spec.",
                    where=call,
                )
                for call in unknown
            ]
            checked = len(self.calls) - sum(1 for c in self.calls if not c.operation)
            if broken:
                status, message = (
                    Status.FAILED,
                    f"{len(broken)} of {len(self.calls)} responses break the spec.",
                )
            elif unknown:
                status, message = (
                    Status.WARNED,
                    f"{len(unknown)} call(s) aren't in the spec; {checked} matched it.",
                )
            else:
                status, message = Status.PASSED, f"All {len(self.calls)} responses match the spec."
            results.append(
                CheckResult(
                    CONTRACT,
                    Category.FUNCTIONAL,
                    status,
                    target=target,
                    message=message,
                    metrics={"calls": float(len(self.calls)), "broken": float(len(broken))},
                    findings=findings,
                    evidence=evidence,
                )
            )
            evidence = []
        slow = [c for c in self.calls if c.ms > slow_ms]
        times = sorted(c.ms for c in self.calls)
        p95 = times[min(len(times) - 1, round(0.95 * (len(times) - 1)))]
        results.append(
            CheckResult(
                LATENCY,
                Category.PERFORMANCE,
                Status.WARNED if slow else Status.PASSED,
                target=target,
                message=(
                    f"{len(slow)} call(s) slower than {slow_ms:g} ms; "
                    f"the slowest took {times[-1]:.0f} ms."
                    if slow
                    else f"{len(times)} call(s), the slowest in {times[-1]:.0f} ms."
                ),
                hint="Raise api_response_ms in [tool.prodigyqa.thresholds] if this is expected."
                if slow
                else "",
                gate=False,
                metrics={
                    "calls": float(len(times)),
                    "max_ms": round(times[-1], 1),
                    "p95_ms": round(p95, 1),
                },
                findings=[
                    Finding(
                        "slow-call",
                        f"{c.method} {c.url} took {c.ms:.0f} ms.",
                        Severity.MINOR,
                        where=c.url,
                    )
                    for c in slow[:20]
                ],
                evidence=evidence,
            )
        )
        return results

    def close(self) -> None:
        """Close the connections."""
        self._client.close()
        if self._portal is not None:
            self._portal.call(self._async.aclose)
            self._portal_cm.__exit__(None, None, None)
            self._portal = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _safe_url(url: httpx.URL) -> str:
    """The URL without its query string, which can carry tokens."""
    return str(url.copy_with(query=None, fragment=None))

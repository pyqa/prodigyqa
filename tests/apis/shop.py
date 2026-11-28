"""A tiny shop API for the API track's tests: ``clean`` follows its spec, ``buggy`` doesn't.

Standard library only, so the tests need nothing but Schemathesis.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

ITEM = {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}
SPEC: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "shop", "version": "1"},
    "paths": {
        "/items/{item_id}": {
            "get": {
                "parameters": [
                    {
                        "name": "item_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer", "minimum": 0, "maximum": 1000},
                    }
                ],
                "responses": {
                    "200": {
                        "description": "The item",
                        "content": {"application/json": {"schema": ITEM}},
                    },
                    "400": {"description": "Not an item id"},
                    "404": {"description": "No such item"},
                },
            }
        },
        "/secure": {
            "get": {
                "security": [{"token": []}],
                "responses": {
                    "200": {
                        "description": "Secret",
                        "content": {"application/json": {"schema": ITEM}},
                    },
                    "401": {"description": "No valid token"},
                },
            }
        },
    },
    "components": {"securitySchemes": {"token": {"type": "http", "scheme": "bearer"}}},
}
_ID = re.compile(r"^/items/(\d+)$")

Start = Callable[[str, list[tuple[str, str]]], Any]
Headers = tuple[tuple[str, str], ...]
# The same API without /secure, for testing the app in-process.
PUBLIC = {**SPEC, "paths": {k: v for k, v in SPEC["paths"].items() if k != "/secure"}}


def _make(buggy: bool) -> Callable[[dict[str, Any], Start], Iterable[bytes]]:
    def app(environ: dict[str, Any], start: Start) -> Iterable[bytes]:
        path, method = environ["PATH_INFO"], environ["REQUEST_METHOD"]

        def send(status: str, body: Any = None, headers: Headers = ()) -> list[bytes]:
            data = b"" if body is None else json.dumps(body).encode()
            start(status, [("Content-Type", "application/json"), *headers])
            return [data] if method != "HEAD" else [b""]

        if path == "/openapi.json":
            return send("200 OK", SPEC)
        if path == "/public.json":
            return send("200 OK", PUBLIC)
        known = path == "/secure" or path.startswith("/items/")
        if known and method not in {"GET", "HEAD"}:
            return send("405 Method Not Allowed", {"error": "method"}, (("Allow", "GET, HEAD"),))
        if path == "/secure":
            authorized = environ.get("HTTP_AUTHORIZATION") == "Bearer s3cret"
            if buggy or authorized:
                return send("200 OK", {"name": "secret"})
            return send("401 Unauthorized", {"error": "token"})
        if path.startswith("/items/"):
            match = _ID.match(path)
            if not match:
                if buggy:
                    return send("500 Internal Server Error", {"error": "boom"})
                return send("400 Bad Request", {"error": "id"})
            item_id = int(match[1])
            if item_id > 1000:
                return send("400 Bad Request", {"error": "id"})
            # Boundary values, which Schemathesis's coverage phase always tries.
            if buggy and item_id == 1000:
                return send("500 Internal Server Error", {"error": "off by one"})
            if buggy and item_id == 0:
                return send("200 OK", {"title": "no name"})
            return send("200 OK", {"name": f"item {item_id}"})
        return send("404 Not Found", {"error": "path"})

    return app


clean = _make(buggy=False)
buggy = _make(buggy=True)

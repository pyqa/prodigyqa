"""A small shop API to fuzz. Standard library only, so it runs anywhere.

In your project this is your FastAPI, Flask or Django app: prodigyqa imports
it by name (``app = "shop_api:app"`` in prodigyqa.toml) and fuzzes it in-process,
with no server to start. Or point ``specs`` at a URL to fuzz a running API.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

ITEMS = {1: "Coffee beans", 2: "Teapot", 3: "Mug"}

SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "Shop", "version": "1.0"},
    "paths": {
        "/items/{item_id}": {
            "get": {
                "summary": "One item",
                "parameters": [
                    {
                        "name": "item_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer", "minimum": 1},
                    }
                ],
                "responses": {
                    "200": {
                        "description": "The item",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id", "name"],
                                    "properties": {
                                        "id": {"type": "integer"},
                                        "name": {"type": "string"},
                                    },
                                }
                            }
                        },
                    },
                    "400": {"description": "Not an item id"},
                    "404": {"description": "No such item"},
                },
            }
        }
    },
}

_ITEM = re.compile(r"^/items/([^/]+)$")


def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
    """Answer one request, as any WSGI framework would."""
    method, path = environ["REQUEST_METHOD"], environ["PATH_INFO"]

    def reply(status: str, body: object, *headers: tuple[str, str]) -> list[bytes]:
        start_response(status, [("Content-Type", "application/json"), *headers])
        return [b""] if method == "HEAD" else [json.dumps(body).encode()]

    if path == "/openapi.json":
        return reply("200 OK", SPEC)
    match = _ITEM.match(path)
    if not match:
        return reply("404 Not Found", {"error": "no such path"})
    if method not in {"GET", "HEAD"}:
        return reply("405 Method Not Allowed", {"error": "read only"}, ("Allow", "GET, HEAD"))
    if not match[1].isdigit() or int(match[1]) < 1:
        return reply("400 Bad Request", {"error": "item_id must be a whole number from 1"})
    item_id = int(match[1])
    if item_id not in ITEMS:
        return reply("404 Not Found", {"error": "no such item"})
    return reply("200 OK", {"id": item_id, "name": ITEMS[item_id]})

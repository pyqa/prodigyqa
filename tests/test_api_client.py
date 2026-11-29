"""The api fixture: hand-written API calls, timed and checked against the spec."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from prodigyqa.api.client import (
    API,
    APIError,
    ContractError,
    Spec,
    expand,
    read_document,
)
from prodigyqa.config import APIConfig
from prodigyqa.results import Status
from tests.apis import shop

HERE = Path(__file__).parent


def _api(app: str = "tests.apis.shop:clean", **settings: Any) -> API:
    return API(APIConfig(app=app, specs=("/openapi.json",), **settings), base=HERE.parent)


# --- Headers ------------------------------------------------------------------


def test_headers_read_secrets_from_the_environment() -> None:
    headers = (("Authorization", "Bearer ${TOKEN}"), ("X-Team", "qa"))
    expanded = expand(headers, {"TOKEN": "s3cret"})
    assert expanded == {"Authorization": "Bearer s3cret", "X-Team": "qa"}
    with pytest.raises(APIError, match="TOKEN, ZONE"):
        expand((("A", "${ZONE} ${TOKEN}"),), {"TOKEN": ""})


# --- The spec -----------------------------------------------------------------

SPEC_30: dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "t", "version": "1"},
    "paths": {
        "/users/{id}": {
            "get": {
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/User"}}
                        },
                    },
                    "4XX": {"$ref": "#/components/responses/Problem"},
                }
            }
        },
        "/users/me": {"get": {"responses": {"204": {"description": "no body"}}}},
    },
    "components": {
        "schemas": {
            "User": {
                "type": "object",
                "required": ["id", "nickname"],
                "properties": {
                    "id": {"type": "integer"},
                    "nickname": {"type": "string", "nullable": True},
                },
            }
        },
        "responses": {
            "Problem": {
                "description": "problem",
                "content": {
                    "application/problem+json": {
                        "schema": {"type": "object", "required": ["title"]}
                    }
                },
            }
        },
    },
}


def test_operations_prefer_fixed_paths_to_templates() -> None:
    spec = Spec.parse(SPEC_30)
    assert spec.operation("GET", "/users/me").label == "GET /users/me"  # type: ignore[union-attr]
    assert spec.operation("get", "/users/42/").label == "GET /users/{id}"  # type: ignore[union-attr]
    assert spec.operation("POST", "/users/42") is None
    assert spec.operation("GET", "/v1/users/42", prefix="/v1") is not None


def test_responses_are_checked_with_refs_ranges_and_nullable() -> None:
    spec = Spec.parse(SPEC_30)
    user = spec.operation("GET", "/users/1")
    assert user is not None
    ok = json.dumps({"id": 1, "nickname": None}).encode()
    assert spec.check(user, 200, "application/json; charset=utf-8", ok) == []
    wrong = json.dumps({"id": "1"}).encode()
    problems = spec.check(user, 200, "application/json", wrong)
    assert any("body.id" in p and "integer" in p for p in problems)
    assert any("nickname" in p for p in problems)
    assert spec.check(user, 500, "application/json", ok) == [
        "status 500 is not documented (documented: 200, 4XX)"
    ]
    assert spec.check(user, 404, "application/problem+json", b'{"title": "gone"}') == []
    assert spec.check(user, 404, "application/problem+json", b"{}")
    assert "content type text/html" in spec.check(user, 200, "text/html", b"<p>")[0]
    assert spec.check(user, 200, "application/json", b"not json") == [
        "the body is not valid JSON, though the spec says application/json"
    ]


def test_only_openapi_3_specs_are_read() -> None:
    with pytest.raises(APIError, match="OpenAPI 3"):
        Spec.parse({"swagger": "2.0"})
    assert read_document("openapi: 3.1.0\npaths: {}\n", "spec.yaml") == {
        "openapi": "3.1.0",
        "paths": {},
    }
    with pytest.raises(APIError, match="not an OpenAPI document"):
        read_document("[1, 2]", "spec.json")


# --- Calls against a real app, in-process -------------------------------------


def test_a_clean_api_passes_and_every_call_is_recorded() -> None:
    with _api() as api:
        item = api.get("/items/7").expect_status(200).expect_json(name="item 7").json()
        assert item == {"name": "item 7"}
        api.get("/items/abc").expect_status(400)
        checks = {c.name: c for c in api.checks("test_shop", slow_ms=60_000)}
    assert checks["api-contract"].status is Status.PASSED
    assert checks["api-contract"].message == "All 2 responses match the spec."
    assert checks["api-latency"].status is Status.PASSED
    calls = checks["api-contract"].evidence[0].data
    assert isinstance(calls, list)
    assert [c["operation"] for c in calls if isinstance(c, dict)] == ["GET /items/{item_id}"] * 2


def test_a_response_that_breaks_the_spec_fails_at_the_call() -> None:
    with _api("tests.apis.shop:buggy") as api:
        with pytest.raises(ContractError, match=r"GET /items/\{item_id\} answered 200.*name"):
            api.get("/items/0")
        with pytest.raises(ContractError, match="status 500 is not documented"):
            api.get("/items/abc")
        contract = api.checks("t", slow_ms=60_000)[0]
    assert contract.status is Status.FAILED
    assert [f.rule for f in contract.findings] == ["breaks-spec", "breaks-spec"]


def test_calls_outside_the_spec_warn_and_slow_calls_warn() -> None:
    with _api() as api:
        api.get("/nowhere").expect_status(404)
        contract, latency = api.checks("t", slow_ms=0)
    assert contract.status is Status.WARNED
    assert contract.findings[0].rule == "not-in-spec"
    assert latency.status is Status.WARNED
    assert latency.gate is False
    assert latency.metrics["calls"] == 1


def test_assertions_say_what_was_wrong() -> None:
    with _api() as api:
        response = api.get("/items/7")
        with pytest.raises(AssertionError, match="answered 200, expected 201 or 202"):
            response.expect_status(201, 202)
        with pytest.raises(AssertionError, match=r"body.name is 'item 7', expected 'x'"):
            response.expect_json({"name": "x"})
        with pytest.raises(AssertionError, match=r"body\.id is missing"):
            response.expect_json(id=7)
        with pytest.raises(AssertionError, match="is not of type"):
            response.expect_schema({"type": "object", "properties": {"name": {"type": "integer"}}})
        with pytest.raises(AssertionError, match="expected under 0 ms"):
            response.expect_faster_than(0)
        assert repr(response).startswith("<Response GET /items/7 200 in")


def test_without_a_spec_calls_are_still_timed() -> None:
    api = API(APIConfig(app="tests.apis.shop:clean"), base=HERE.parent)
    api.get("/items/1")
    assert [c.name for c in api.checks("t", slow_ms=60_000)] == ["api-latency"]
    api.close()


def test_query_strings_stay_out_of_the_report() -> None:
    with _api() as api:
        api.get("/items/7", params={"token": "s3cret"})
        assert "s3cret" not in json.dumps([c.to_dict() for c in api.checks("t", slow_ms=1e6)])


def test_a_spec_file_and_a_missing_one(tmp_path: Path) -> None:
    (tmp_path / "openapi.json").write_text(json.dumps(shop.SPEC), "utf-8")
    settings = APIConfig(app="tests.apis.shop:clean", specs=("openapi.json",))
    import sys

    sys.path.insert(0, str(HERE.parent))
    with API(settings, base=tmp_path) as api:
        assert api.spec is not None
        assert len(api.spec.operations) == 2
    with pytest.raises(APIError, match="can't be read"):
        API(APIConfig(app="tests.apis.shop:clean", specs=("gone.json",)), base=tmp_path)
    with pytest.raises(APIError, match="didn't load: it answered 404"):
        API(APIConfig(app="tests.apis.shop:clean", specs=("/nope.json",)), base=HERE.parent)
    with pytest.raises(APIError, match="Couldn't import the app"):
        API(APIConfig(app="no_such_module:app"), base=tmp_path)


async def _asgi(scope: dict[str, Any], receive: Any, send: Any) -> None:
    assert scope["type"] == "http"
    body = json.dumps({"path": scope["path"]}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


def test_an_asgi_app_is_called_in_process() -> None:
    with API(APIConfig(app="tests.test_api_client:_asgi"), base=HERE.parent) as api:
        assert api.get("/hello").expect_status(200).json() == {"path": "/hello"}


# --- The fixture, end to end --------------------------------------------------

FIXTURE_TESTS = """
def test_item(api):
    api.get("/items/7").expect_status(200).expect_json(name="item 7")

def test_broken(api):
    api.get("/items/0")
"""


def test_the_api_fixture_in_a_run(pytester: pytest.Pytester) -> None:
    pytester.syspathinsert(HERE.parent)
    pytester.makefile(
        ".toml",
        prodigyqa='[api]\napp = "tests.apis.shop:buggy"\nspecs = ["/openapi.json"]\n',
    )
    pytester.makepyfile(test_shop=FIXTURE_TESTS)
    result = pytester.runpytest("-p", "no:playwright", "--qa-report=out")
    result.assert_outcomes(passed=1, failed=1)
    assert "breaks the spec" in result.stdout.str()
    data = json.loads((pytester.path / "out" / "results.json").read_text("utf-8"))
    contract = {
        c["target"].split("::")[-1]: c["status"]
        for c in data["checks"]
        if c["name"] == "api-contract"
    }
    assert contract == {"test_item": "passed", "test_broken": "failed"}


def test_the_api_fixture_explains_a_missing_secret(pytester: pytest.Pytester) -> None:
    pytester.makefile(
        ".toml",
        prodigyqa='[api]\nbase_url = "http://localhost:1"\nheaders = { X = "${NOPE_TOKEN}" }\n',
    )
    pytester.makepyfile("def test_x(api): pass")
    result = pytester.runpytest("-p", "no:playwright")
    result.assert_outcomes(errors=1)
    assert "NOPE_TOKEN" in result.stdout.str()

"""AI cost: reading usage, metering httpx and requests, the checks, the config."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import requests
from requests.adapters import BaseAdapter

from prodigyqa.ai import (
    AICall,
    Usage,
    check_ai_cost,
    cost_usd,
    parse_usage,
    price_of,
    provider_of,
    recording,
)
from prodigyqa.ai import meter as meter_module
from prodigyqa.config import AIConfig, ConfigError, ModelPrice, load_config
from prodigyqa.nfr.checks import Thresholds, check_ai_calls, check_observability
from prodigyqa.nfr.visit import PageVisit, request_ids, same_site
from prodigyqa.results import Category, Severity, Status

OPENAI = "https://api.openai.com/v1/chat/completions"
CHAT = {"model": "gpt-5-mini-2026-08-07", "usage": {"prompt_tokens": 120, "completion_tokens": 30}}


@pytest.fixture(autouse=True)
def _installed() -> None:
    meter_module.install(("llm.internal.example",))


# --- providers and usage -----------------------------------------------------


@pytest.mark.parametrize(
    ("host", "provider"),
    [
        ("api.openai.com", "openai"),
        ("API.Anthropic.com", "anthropic"),
        ("generativelanguage.googleapis.com", "google"),
        ("us-central1-aiplatform.googleapis.com", "google"),
        ("myco.openai.azure.com", "azure-openai"),
        ("bedrock-runtime.us-east-1.amazonaws.com", "bedrock"),
        ("llm.internal.example", "gateway"),
        ("api.example.com", None),
        ("", None),
        (None, None),
    ],
)
def test_provider_of_knows_model_apis(host: str | None, provider: str | None) -> None:
    assert provider_of(host, ["llm.internal.example"]) == provider


@pytest.mark.parametrize(
    ("body", "usage"),
    [
        (CHAT, Usage("gpt-5-mini-2026-08-07", 120, 30)),
        (
            {
                "model": "claude-x",
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 1,
                },
            },
            Usage("claude-x", 111, 5),
        ),
        ({"usage": {"inputTokens": 7, "outputTokens": 3}}, Usage("", 7, 3)),
        (
            {
                "modelVersion": "gemini-x",
                "usageMetadata": {
                    "promptTokenCount": 9,
                    "candidatesTokenCount": 4,
                    "thoughtsTokenCount": 2,
                },
            },
            Usage("gemini-x", 9, 6),
        ),
        ({"usage": {"tokens": {"input_tokens": 3, "output_tokens": 1}}}, Usage("", 3, 1)),
        ({"model": "e", "usage": {"prompt_tokens": 8, "total_tokens": 8}}, Usage("e", 8, 0)),
        ({"usage": {"total": 1}}, None),
        ({"choices": []}, None),
        ([1, 2], None),
    ],
)
def test_parse_usage_reads_every_providers_shape(body: Any, usage: Usage | None) -> None:
    assert parse_usage(body) == usage


# --- metering ----------------------------------------------------------------


def _openai_transport(body: Any = CHAT, status: int = 200) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(status, json=body))


def test_httpx_calls_are_metered_without_keeping_the_prompt() -> None:
    client = httpx.Client(transport=_openai_transport())
    with recording() as calls:
        client.post(OPENAI, json={"messages": [{"content": "secret prompt"}]})
        client.get("https://api.example.com/other")
    [call] = calls
    assert (call.provider, call.model, call.input_tokens, call.output_tokens) == (
        "openai",
        "gpt-5-mini-2026-08-07",
        120,
        30,
    )
    assert "secret" not in json.dumps(call.to_dict())
    assert AICall.from_dict(call.to_dict()) == call


def test_calls_outside_a_recording_or_that_fail_are_not_counted() -> None:
    httpx.Client(transport=_openai_transport()).post(OPENAI, json={})
    with recording() as calls:
        httpx.Client(transport=_openai_transport(status=429)).post(OPENAI, json={})
    assert calls == []


def test_async_httpx_calls_are_metered() -> None:
    async def call() -> None:
        async with httpx.AsyncClient(transport=_openai_transport()) as client:
            await client.post(OPENAI, json={"a": 1})

    with recording() as calls:
        asyncio.run(call())
    assert calls[0].tokens == 150


def test_streamed_calls_are_counted_but_not_read() -> None:
    body = json.dumps(CHAT).encode()
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, stream=httpx.ByteStream(body))
    )
    client = httpx.Client(transport=transport)
    with recording() as calls:
        request = client.build_request("POST", OPENAI, json={"stream": True})
        response = client.send(request, stream=True)
        assert response.read()  # the caller still gets the whole body
    assert not calls[0].metered
    assert calls[0].tokens == 0


def test_the_same_request_has_the_same_fingerprint_whatever_the_key() -> None:
    client = httpx.Client(transport=_openai_transport())
    google = "https://generativelanguage.googleapis.com/v1/models/g:generateContent"
    with recording() as calls:
        client.post(f"{google}?key=one", json={"q": 1})
        client.post(f"{google}?key=two", json={"q": 1})
        client.post(google, json={"q": 2})
    assert calls[0].fingerprint == calls[1].fingerprint != calls[2].fingerprint


class _Adapter(BaseAdapter):
    def send(self, request: Any, *_args: Any, **_kwargs: Any) -> requests.Response:
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(CHAT).encode()
        response.url = request.url
        response.request = request
        return response

    def close(self) -> None:
        pass


def test_requests_calls_are_metered() -> None:
    session = requests.Session()
    session.mount("https://", _Adapter())
    with recording() as calls:
        session.post(OPENAI, json={"a": 1})
        session.post(OPENAI, data="text body")
        session.post(OPENAI, json={"a": 1}, stream=True)
    assert [c.metered for c in calls] == [True, True, False]


def test_bodies_that_cannot_be_hashed_or_parsed_are_handled() -> None:
    assert meter_module._bytes(iter([b"x"])) is None
    assert meter_module._bytes(None) is None
    with recording() as calls:
        meter_module.observe("POST", OPENAI, None, 200, b"data: not json")
    assert not calls[0].metered


# --- the ai-cost check -------------------------------------------------------


def _call(model: str = "gpt-5-mini-2026-08-07", tokens: int | None = 1000, fp: str = "a") -> AICall:
    return AICall("openai", model, tokens, None if tokens is None else tokens // 2, fp)


PRICES = (ModelPrice("gpt-5", 1.0, 10.0), ModelPrice("gpt-5-mini", 0.25, 2.0))


def test_price_of_picks_the_longest_matching_model() -> None:
    assert price_of("gpt-5-mini-2026", PRICES) == PRICES[1]
    assert price_of("gpt-5", PRICES) == PRICES[0]
    assert price_of("claude", PRICES) is None


def test_cost_is_per_million_tokens() -> None:
    assert cost_usd(_call(tokens=1_000_000), PRICES) == pytest.approx(0.25 + 1.0)
    assert cost_usd(_call(tokens=None), PRICES) is None
    assert cost_usd(_call(model="claude"), PRICES) is None


def test_no_model_calls_means_no_check() -> None:
    assert check_ai_cost({"t": []}, AIConfig()) is None


def test_usage_within_budget_passes_with_the_totals() -> None:
    result = check_ai_cost({"t1": [_call()], "t2": [_call(fp="b")]}, AIConfig(prices=PRICES))
    assert result is not None
    assert result.status is Status.PASSED
    assert result.category is Category.AI_COST
    assert result.metrics == {
        "calls": 2.0,
        "tests": 2.0,
        "input_tokens": 2000.0,
        "output_tokens": 1000.0,
        "cost_usd": 0.0025,
    }
    assert result.message == "2 model call(s), 2,000 tokens in and 1,000 out, $0.0025."
    assert result.evidence[0].data == {"gpt-5-mini-2026-08-07": 2}


def test_going_over_the_budget_fails() -> None:
    settings = AIConfig(budget_usd=0.001, prices=PRICES)
    result = check_ai_cost({"t": [_call(), _call(fp="b")]}, settings)
    assert result is not None
    assert result.status is Status.FAILED
    assert result.findings[0].rule == "over-budget"


def test_a_model_with_no_price_warns_when_there_is_a_budget() -> None:
    result = check_ai_cost({"t": [_call(model="claude")]}, AIConfig(budget_usd=1, prices=PRICES))
    assert result is not None
    assert result.status is Status.WARNED
    assert result.findings[0].message == "No price for claude, so the budget can't count it."
    assert "cost_usd" not in result.metrics


def test_heavy_tests_and_repeated_calls_warn_and_say_which_test() -> None:
    calls = {"tests/a.py::heavy": [_call(tokens=30_000)], "tests/a.py::twice": [_call(), _call()]}
    result = check_ai_cost(calls, AIConfig(tokens_per_test=20_000))
    assert result is not None
    assert result.status is Status.WARNED
    found = {(f.rule, f.where) for f in result.findings}
    assert found == {
        ("tokens-per-test", "tests/a.py::heavy"),
        ("repeated-call", "tests/a.py::twice"),
    }


def test_unmetered_calls_are_noted_without_warning() -> None:
    result = check_ai_cost({"t": [_call(tokens=None)]}, AIConfig())
    assert result is not None
    assert result.status is Status.PASSED
    assert result.findings[0].severity is Severity.INFO


# --- the config --------------------------------------------------------------


def test_ai_config_from_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.prodigyqa.ai]\n"
        "budget_usd = 0.5\ntokens_per_test = 20000\nhosts = ['llm.internal']\n"
        "[tool.prodigyqa.ai.prices]\n"
        '"gpt-5-mini" = { input = 0.25, output = 2 }\n',
        "utf-8",
    )
    assert load_config(tmp_path).ai == AIConfig(
        budget_usd=0.5,
        tokens_per_test=20000,
        prices=(ModelPrice("gpt-5-mini", 0.25, 2.0),),
        hosts=("llm.internal",),
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("[tool.prodigyqa]\nai = 1", "ai must be a table"),
        ("[tool.prodigyqa.ai]\nbudget = 1", "unknown ai key"),
        ("[tool.prodigyqa.ai]\nprices = 1", "ai.prices must be a table"),
        ("[tool.prodigyqa.ai.prices]\nm = { input = 1 }", "must have input and output"),
        ("[tool.prodigyqa.ai.prices]\nm = { input = -1, output = 1 }", "at least 0"),
        ("[tool.prodigyqa.ai]\ntokens_per_test = 0", "tokens_per_test"),
        ("[tool.prodigyqa.ai]\nbudget_usd = 1", "needs ai.prices"),
    ],
)
def test_bad_ai_config_says_how_to_fix_it(tmp_path: Path, body: str, message: str) -> None:
    (tmp_path / "pyproject.toml").write_text(body, "utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)


# --- the page checks ---------------------------------------------------------


def test_request_ids_and_same_site() -> None:
    assert request_ids({"X-Request-ID": "1", "Server": "x", "traceresponse": "t"}) == [
        "traceresponse",
        "x-request-id",
    ]
    assert same_site("api.shop.example", "www.shop.example")
    assert same_site("api.shop.co.uk", "shop.co.uk")
    assert not same_site("evil.co.uk", "shop.co.uk")
    assert same_site("127.0.0.1", "127.0.0.1")
    assert not same_site("", "shop.example")


def _visit(**kwargs: Any) -> PageVisit:
    return PageVisit(url="https://shop.example/", status=200, **kwargs)


def test_a_traceable_page_passes_observability() -> None:
    visit = _visit(request_ids=["traceresponse"], api_calls=2, traced_calls=2, identified_calls=1)
    result = check_observability(visit, Thresholds())
    assert result.status is Status.PASSED
    assert result.evidence[0].data == ["traceresponse"]


def test_an_untraceable_page_warns_but_never_fails() -> None:
    result = check_observability(_visit(api_calls=3), Thresholds())
    assert result.status is Status.WARNED
    assert not result.gate
    rules = [f.rule for f in result.findings]
    assert rules == ["no-request-id", "api-no-request-id", "no-trace-context"]


def test_a_page_with_no_api_calls_only_needs_a_request_id() -> None:
    result = check_observability(_visit(request_ids=["x-request-id"]), Thresholds())
    assert result.status is Status.PASSED
    assert result.message == "The page's response carries a request id."


def test_a_page_calling_a_model_api_from_the_browser_fails() -> None:
    result = check_ai_calls(_visit(ai_calls={"api.openai.com": 2}), Thresholds())
    assert result.status is Status.FAILED
    assert (
        result.findings[0].message == "The page calls api.openai.com from the browser (2 time(s))."
    )
    assert check_ai_calls(_visit(), Thresholds()).status is Status.PASSED


# --- in a pytest run ---------------------------------------------------------

SUITE = """
import httpx

CHAT = {"model": "gpt-5-mini", "usage": {"prompt_tokens": 100, "completion_tokens": 50}}
URL = "https://api.openai.com/v1/chat/completions"


def client():
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=CHAT)))


def test_asks_twice():
    c = client()
    c.post(URL, json={"q": 1})
    c.post(URL, json={"q": 1})


def test_no_model():
    pass
"""


def test_qa_nfr_adds_an_ai_cost_check_for_the_run(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml(
        "[tool.prodigyqa.ai]\nbudget_usd = 1\n"
        '[tool.prodigyqa.ai.prices]\n"gpt-5-mini" = { input = 0.25, output = 2 }\n'
    )
    pytester.makepyfile(SUITE)
    result = pytester.runpytest("--qa-nfr", "--qa-report=out", "-p", "no:randomly")
    result.assert_outcomes(passed=2)
    data = json.loads((pytester.path / "out" / "results.json").read_text("utf-8"))
    [check] = [c for c in data["checks"] if c["name"] == "ai-cost"]
    assert check["status"] == "warned"  # the repeated call
    assert check["metrics"]["calls"] == 2
    assert check["metrics"]["cost_usd"] == pytest.approx(0.00025)
    assert check["findings"][0]["where"].endswith("::test_asks_twice")


def test_without_qa_nfr_nothing_is_metered(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(SUITE)
    pytester.runpytest("--qa-report=out").assert_outcomes(passed=2)
    data = json.loads((pytester.path / "out" / "results.json").read_text("utf-8"))
    assert not [c for c in data["checks"] if c["name"] == "ai-cost"]

"""Which hosts are AI model APIs, and how to read the tokens a response used."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

HOSTS = {
    "api.openai.com": "openai",
    "api.anthropic.com": "anthropic",
    "generativelanguage.googleapis.com": "google",
    "aiplatform.googleapis.com": "google",
    "api.mistral.ai": "mistral",
    "api.cohere.com": "cohere",
    "api.cohere.ai": "cohere",
    "api.groq.com": "groq",
    "api.deepseek.com": "deepseek",
    "api.x.ai": "xai",
    "api.together.xyz": "together",
    "api.fireworks.ai": "fireworks",
    "api.perplexity.ai": "perplexity",
    "openrouter.ai": "openrouter",
}
"""Model APIs by host. Their responses report the tokens each call used."""

_SUFFIXES = {
    ".openai.azure.com": "azure-openai",
    ".services.ai.azure.com": "azure-ai",
    "-aiplatform.googleapis.com": "google",
}


def provider_of(host: str | None, extra: Iterable[str] = ()) -> str | None:
    """The provider behind ``host``, or None when it isn't a model API.

    ``extra`` hosts, such as your own model gateway, count as OpenAI-compatible.
    """
    host = (host or "").lower().rstrip(".")
    if not host:
        return None
    if host in HOSTS:
        return HOSTS[host]
    for suffix, provider in _SUFFIXES.items():
        if host.endswith(suffix):
            return provider
    if host.startswith("bedrock-runtime.") and host.endswith(".amazonaws.com"):
        return "bedrock"
    if host in {h.lower() for h in extra}:
        return "gateway"
    return None


@dataclass(frozen=True, slots=True)
class Usage:
    """The tokens one call used, as the provider reported them."""

    model: str
    input_tokens: int
    output_tokens: int


def _int(value: Any) -> int:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0


def parse_usage(body: Any) -> Usage | None:
    """Read the token counts from a model API's JSON response, in any provider's shape.

    Cached input tokens count as input. Returns None when the response has no usage.
    """
    if not isinstance(body, dict):
        return None
    model = str(body.get("model") or body.get("modelVersion") or "")
    usage = body.get("usage")
    if isinstance(usage, dict):
        if isinstance(usage.get("tokens"), dict):  # Cohere v2
            usage = usage["tokens"]
        keys = (
            ("prompt_tokens", "completion_tokens"),  # OpenAI chat and compatible APIs
            ("input_tokens", "output_tokens"),  # Anthropic, OpenAI responses, Cohere
            ("inputTokens", "outputTokens"),  # Bedrock
        )
        for into, out in keys:
            if into in usage or out in usage:
                cached = _int(usage.get("cache_creation_input_tokens")) + _int(
                    usage.get("cache_read_input_tokens")
                )
                return Usage(model, _int(usage.get(into)) + cached, _int(usage.get(out)))
    metadata = body.get("usageMetadata")  # Gemini and Vertex AI
    if isinstance(metadata, dict):
        output = _int(metadata.get("candidatesTokenCount")) + _int(
            metadata.get("thoughtsTokenCount")
        )
        return Usage(model, _int(metadata.get("promptTokenCount")), output)
    return None

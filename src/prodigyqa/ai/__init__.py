"""What tests spend on model APIs, and pages that call them from the browser.

With ``--qa-nfr`` (or ``prodigyqa check --tests``), every call a test makes to
a model API through httpx or requests (so the OpenAI, Anthropic, Google and
most other SDKs) is metered: provider, model and tokens, never the prompt.
The run gets one ``ai-cost`` check, held to the budgets in
``[tool.prodigyqa.ai]``. Every page checked also gets an ``ai-cost`` check
that fails if the page calls a model API from the browser.
"""

from __future__ import annotations

from prodigyqa.ai.check import check_ai_cost, cost_usd, price_of
from prodigyqa.ai.meter import AICall, recording
from prodigyqa.ai.providers import Usage, parse_usage, provider_of

__all__ = [
    "AICall",
    "Usage",
    "check_ai_cost",
    "cost_usd",
    "parse_usage",
    "price_of",
    "provider_of",
    "recording",
]

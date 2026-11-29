"""The ai-cost check: what the tests spent on model APIs, against your budgets."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence

from prodigyqa.ai.meter import AICall
from prodigyqa.config import AIConfig, ModelPrice
from prodigyqa.results import Category, CheckResult, Evidence, Finding, Severity, Status

MAX_LISTED = 20
"""Tests listed per finding kind, so a big suite can't flood the report."""


def price_of(model: str, prices: Sequence[ModelPrice]) -> ModelPrice | None:
    """The price whose model name is the longest prefix of ``model``.

    So ``"gpt-5-mini"`` prices ``"gpt-5-mini-2026-08-07"`` but not ``"gpt-5"``.
    """
    matches = [p for p in prices if model == p.model or model.startswith(p.model)]
    return max(matches, key=lambda p: len(p.model), default=None)


def cost_usd(call: AICall, prices: Sequence[ModelPrice]) -> float | None:
    """What one call cost, or None when it wasn't metered or its model has no price."""
    price = price_of(call.model, prices)
    if price is None or not call.metered:
        return None
    return ((call.input_tokens or 0) * price.input + (call.output_tokens or 0) * price.output) / 1e6


def check_ai_cost(
    calls_by_test: Mapping[str, Sequence[AICall]],
    settings: AIConfig,
    *,
    target: str = "",
) -> CheckResult | None:
    """One ``ai-cost`` check for the run, or None when no test called a model API."""
    calls = [c for test in calls_by_test.values() for c in test]
    if not calls:
        return None
    findings: list[Finding] = []
    prices = settings.prices
    costs = [cost_usd(c, prices) for c in calls]
    priced = [c for c in costs if c is not None]
    total = sum(priced)
    unpriced = sorted(
        {
            c.model or c.provider
            for c, cost in zip(calls, costs, strict=True)
            if cost is None and c.metered
        }
    )

    if settings.budget_usd is not None and total > settings.budget_usd:
        findings.append(
            Finding(
                "over-budget",
                f"The tests spent ${total:.4f} on model calls, over the ${settings.budget_usd:.4f} "
                "budget.",
                Severity.SERIOUS,
                hint="Use a smaller model or shorter prompts in tests, or raise budget_usd.",
            )
        )
    if settings.budget_usd is not None and unpriced:
        findings.append(
            Finding(
                "no-price",
                f"No price for {', '.join(unpriced)}, so the budget can't count it.",
                Severity.MODERATE,
                hint="Add it to prices in [tool.prodigyqa.ai], in USD per million tokens.",
            )
        )
    if settings.tokens_per_test is not None:
        heavy = sorted(
            ((sum(c.tokens for c in test), node) for node, test in calls_by_test.items()),
            reverse=True,
        )
        for used, node in [h for h in heavy if h[0] > settings.tokens_per_test][:MAX_LISTED]:
            findings.append(
                Finding(
                    "tokens-per-test",
                    f"Used {used:,} tokens, over the {settings.tokens_per_test:,} per test.",
                    Severity.MODERATE,
                    hint="Trim the prompt or the fixtures it sends, or raise tokens_per_test.",
                    where=node,
                )
            )
    repeated = 0
    for node, test in calls_by_test.items():
        twice = [n for n in Counter(c.fingerprint for c in test).values() if n > 1]
        if twice and repeated < MAX_LISTED:
            repeated += 1
            findings.append(
                Finding(
                    "repeated-call",
                    f"Sent the same request {max(twice)} times in one test.",
                    Severity.MINOR,
                    hint="Reuse the first answer, or cache it in a fixture.",
                    where=node,
                )
            )
    unmetered = sum(1 for c in calls if not c.metered)
    if unmetered:
        findings.append(
            Finding(
                "unmetered",
                f"{unmetered} call(s) didn't report tokens (usually streamed), so aren't counted.",
                Severity.INFO,
            )
        )

    input_tokens = sum(c.input_tokens or 0 for c in calls)
    output_tokens = sum(c.output_tokens or 0 for c in calls)
    metrics = {
        "calls": float(len(calls)),
        "tests": float(sum(1 for t in calls_by_test.values() if t)),
        "input_tokens": float(input_tokens),
        "output_tokens": float(output_tokens),
    }
    if priced:
        metrics["cost_usd"] = round(total, 6)
    worst = max((f.severity.rank for f in findings), default=-1)
    if worst >= Severity.SERIOUS.rank:
        status = Status.FAILED
    elif worst > Severity.INFO.rank:
        status = Status.WARNED
    else:
        status = Status.PASSED
    spent = f", ${total:.4f}" if priced else ""
    by_model = Counter(c.model or c.provider for c in calls)
    return CheckResult(
        "ai-cost",
        Category.AI_COST,
        status,
        target=target,
        message=(
            f"{len(calls)} model call(s), {input_tokens:,} tokens in and "
            f"{output_tokens:,} out{spent}."
        ),
        hint="" if status is Status.PASSED else "See the findings for which tests to look at.",
        metrics=metrics,
        findings=findings,
        evidence=[Evidence("note", "calls by model", data=dict(by_model.most_common()))],
    )

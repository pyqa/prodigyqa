---
title: "Metering AI model cost in tests"
description: "Meter every call your tests make to a model API, such as OpenAI, Anthropic or Gemini, and hold each run to a cost budget, with the total in the same report."
---

# AI cost

Tests that call a model cost money on every run, and a prompt that grows or a
call made twice costs more without anything failing. With the NFR checks on,
prodigyqa meters every call your tests make to a model API and puts the total
in the report, next to everything else:

```bash
prodigyqa check --tests tests/
# or, in plain pytest
pytest --qa-nfr
```

```text
prodigyqa: passed with warnings | 42 checks | 1 needs attention
  WARNED   ai-cost: 18 model call(s), 41,200 tokens in and 6,900 out, $0.0241.
```

There is nothing to add to your tests. Calls through httpx or requests are
seen, so the OpenAI, Anthropic, Google, Mistral and most other SDKs, and
OpenAI-compatible APIs such as OpenRouter, Groq and Bedrock, are covered.
Only the provider, the model, the token counts and a fingerprint of the
request are kept: never the prompt, the answer or the key.

## What it reports

| Finding | Means | Status |
| --- | --- | --- |
| `over-budget` | the run spent more than `budget_usd` | fails |
| `tokens-per-test` | one test used more than `tokens_per_test` | warns, names the test |
| `repeated-call` | a test sent the very same request twice | warns, names the test |
| `no-price` | a budget is set, but a model has no price | warns |
| `unmetered` | streamed calls, whose tokens the response doesn't report | noted |

With no budgets set, it just counts. When no test calls a model, there is no
`ai-cost` check at all.

Every page prodigyqa checks also gets an `ai-cost` check, which fails if the
page calls a model API from the browser: the key would ship to every visitor.

## Budgets and prices

Prices change and differ by plan, so prodigyqa ships none. Give the ones you
pay, in USD per million tokens; a name matches by prefix, so `"gpt-5-mini"`
also prices `gpt-5-mini-2026-08-07`:

```toml
[tool.prodigyqa.ai]
budget_usd = 0.50          # the whole run; over it fails
tokens_per_test = 20000    # one test; over it warns
hosts = ["llm.internal.example"]   # your own gateway, read as OpenAI-compatible

[tool.prodigyqa.ai.prices]
"gpt-5-mini" = { input = 0.25, output = 2.00 }
"claude-haiku" = { input = 1.00, output = 5.00 }
```

## What it doesn't claim

- Calls made by another process, such as a server your tests start, aren't
  seen; meter them there, or test through its API and watch its own bills.
- Streamed responses report tokens in their last event, which prodigyqa
  doesn't read, so they are counted as calls only.
- Cached input tokens are counted at the input price.

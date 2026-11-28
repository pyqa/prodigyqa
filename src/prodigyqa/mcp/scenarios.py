"""Scenario files: call a tool with arguments you choose and say what must come back.

A scenario file is TOML, so it needs nothing beyond the standard library:

.. code-block:: toml

    [[scenario]]
    name = "adds two numbers"
    tool = "add"
    arguments = { a = 2, b = 2 }
    expect = { structured = { result = 4 }, contains = "4", max_ms = 500 }

    [[scenario]]
    name = "rejects text"
    tool = "add"
    arguments = { a = "two", b = 2 }
    expect = { error = true }

Scenarios are the only tool calls prodigyqa makes that can change anything on
the server, and they are the ones you wrote. ``repeat`` runs a scenario more
than once, which gives the latency gate a steadier p95.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prodigyqa.mcp.snapshot import ToolCall

_SCENARIO_KEYS = {"name", "tool", "arguments", "expect", "repeat"}
_EXPECT_KEYS = {"error", "contains", "structured", "max_ms"}


class ScenarioError(ValueError):
    """A scenario file has a mistake. The message says where and how to fix it."""


@dataclass(frozen=True, slots=True)
class Scenario:
    """One tool call and what it must return."""

    name: str
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    error: bool = False
    """Whether the call is expected to fail (``isError`` or a protocol error)."""
    contains: tuple[str, ...] = ()
    """Text that must all appear in the returned text content."""
    structured: Any = None
    """A subset the structured content must match: extra keys are allowed."""
    max_ms: float | None = None
    repeat: int = 1


def _contains(value: Any, where: str) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    msg = f"{where}: expect.contains must be a string or a list of strings."
    raise ScenarioError(msg)


def _scenario(raw: Any, where: str) -> Scenario:
    if not isinstance(raw, dict):
        msg = f"{where}: each [[scenario]] must be a table."
        raise ScenarioError(msg)
    unknown = sorted(set(raw) - _SCENARIO_KEYS)
    if unknown:
        valid = ", ".join(sorted(_SCENARIO_KEYS))
        msg = f"{where}: unknown key(s) {', '.join(unknown)}. Valid: {valid}."
        raise ScenarioError(msg)
    tool = raw.get("tool")
    if not isinstance(tool, str) or not tool:
        msg = f'{where}: every scenario needs tool = "<tool name>".'
        raise ScenarioError(msg)
    arguments = raw.get("arguments", {})
    if not isinstance(arguments, dict):
        msg = f"{where}: arguments must be a table, like arguments = {{ a = 1 }}."
        raise ScenarioError(msg)
    expect = raw.get("expect", {})
    if not isinstance(expect, dict):
        msg = f'{where}: expect must be a table, like expect = {{ contains = "ok" }}.'
        raise ScenarioError(msg)
    unknown = sorted(set(expect) - _EXPECT_KEYS)
    if unknown:
        valid = ", ".join(sorted(_EXPECT_KEYS))
        msg = f"{where}: unknown expect key(s) {', '.join(unknown)}. Valid: {valid}."
        raise ScenarioError(msg)
    repeat = raw.get("repeat", 1)
    if not isinstance(repeat, int) or isinstance(repeat, bool) or not 1 <= repeat <= 100:
        msg = f"{where}: repeat must be a whole number from 1 to 100."
        raise ScenarioError(msg)
    max_ms = expect.get("max_ms")
    if max_ms is not None and (not isinstance(max_ms, int | float) or isinstance(max_ms, bool)):
        msg = f"{where}: expect.max_ms must be a number of milliseconds."
        raise ScenarioError(msg)
    return Scenario(
        name=str(raw.get("name") or tool),
        tool=tool,
        arguments=arguments,
        error=bool(expect.get("error", False)),
        contains=_contains(expect["contains"], where) if "contains" in expect else (),
        structured=expect.get("structured"),
        max_ms=float(max_ms) if max_ms is not None else None,
        repeat=repeat,
    )


def load_scenarios(path: str | Path) -> list[Scenario]:
    """Read every ``[[scenario]]`` from a TOML file."""
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        msg = f"{path}: scenario file not found."
        raise ScenarioError(msg) from exc
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path}: {exc}"
        raise ScenarioError(msg) from exc
    raw = data.get("scenario", [])
    if not isinstance(raw, list):
        msg = f"{path}: write scenarios as [[scenario]] tables."
        raise ScenarioError(msg)
    return [_scenario(item, f"{path}, scenario {i}") for i, item in enumerate(raw, start=1)]


def _matches(expected: Any, actual: Any) -> bool:
    """Subset match: every key in ``expected`` must be in ``actual`` with a matching value."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and _matches(v, actual[k]) for k, v in expected.items()
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(expected) == len(actual)
            and all(_matches(e, a) for e, a in zip(expected, actual, strict=True))
        )
    return bool(expected == actual)


def evaluate(scenario: Scenario, call: ToolCall) -> list[str]:
    """Return what went wrong with one call of a scenario, or an empty list."""
    problems: list[str] = []
    if scenario.error and call.ok:
        problems.append("expected an error, but the call succeeded")
    if not scenario.error and not call.ok:
        reason = call.error or call.text or "no message"
        problems.append(f"the call failed: {reason[:200]}")
    if call.ok or scenario.error:
        problems.extend(
            f"the text does not contain {text!r}"
            for text in scenario.contains
            if text not in call.text
        )
    if scenario.structured is not None and not _matches(scenario.structured, call.structured):
        problems.append(
            f"structured content {call.structured!r} does not match {scenario.structured!r}"
        )
    if scenario.max_ms is not None and call.duration_ms > scenario.max_ms:
        problems.append(f"took {call.duration_ms:.0f} ms, over its {scenario.max_ms:.0f} ms budget")
    return problems

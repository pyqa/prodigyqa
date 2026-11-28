"""Connect to an MCP server once and collect everything the five gates need.

The probe is careful about side effects, because it may point at a real
server:

* it lists tools, resources and prompts, and reads up to three resources;
* it gets prompts that need no arguments;
* it calls a tool name that cannot exist, to see the server refuse it;
* it calls tools with missing arguments only when the server marks them
  ``readOnlyHint: true``, to see it reject bad input;
* it calls nothing else, except the scenarios you wrote.
"""

from __future__ import annotations

import time
import uuid
from typing import TYPE_CHECKING, Any

from prodigyqa.mcp.session import MCPSession, describe_target
from prodigyqa.mcp.snapshot import Access, ServerSnapshot, ToolCall, ToolInfo

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from prodigyqa.mcp.scenarios import Scenario

UNKNOWN_TOOL_LABEL = "probe:unknown-tool"
BAD_ARGUMENTS_LABEL = "probe:missing-arguments"
_MAX_RESOURCE_READS = 3
_MAX_BAD_ARGUMENT_PROBES = 3


def _timed(fn: Callable[[], Any]) -> tuple[Any, float]:
    started = time.perf_counter()
    value = fn()
    return value, (time.perf_counter() - started) * 1000


def _required(tool: ToolInfo) -> list[str]:
    schema = tool.input_schema if isinstance(tool.input_schema, dict) else {}
    required = schema.get("required", [])
    return [r for r in required if isinstance(r, str)] if isinstance(required, list) else []


def _listing(
    session: MCPSession, kind: str, errors: dict[str, str], durations: list[float]
) -> list[Any]:
    if kind not in session.capabilities:
        return []
    try:
        items, took = _timed(getattr(session, kind))
    except Exception as exc:  # noqa: BLE001 - a broken listing is a finding, not a crash
        errors[f"{kind}/list"] = f"{type(exc).__name__}: {exc}"
        return []
    durations.append(took)
    return list(items)


def _accesses(session: MCPSession, resources: list[Any], prompts: list[Any]) -> list[Access]:
    found: list[Access] = []
    for resource in resources[:_MAX_RESOURCE_READS]:
        try:
            session.read(resource.uri)
            found.append(Access("resource", resource.uri, ok=True))
        except Exception as exc:  # noqa: BLE001
            found.append(Access("resource", resource.uri, ok=False, error=str(exc)))
    for prompt in prompts:
        if any(a.required for a in prompt.arguments):
            continue
        try:
            session.prompt(prompt.name)
            found.append(Access("prompt", prompt.name, ok=True))
        except Exception as exc:  # noqa: BLE001
            found.append(Access("prompt", prompt.name, ok=False, error=str(exc)))
    return found


def _probe_calls(session: MCPSession, tools: list[ToolInfo]) -> list[ToolCall]:
    calls = [
        session.call(f"prodigyqa-no-such-tool-{uuid.uuid4().hex[:8]}", label=UNKNOWN_TOOL_LABEL)
    ]
    read_only = [t for t in tools if t.annotations.get("read_only_hint") is True and _required(t)]
    calls.extend(
        session.call(tool.name, {}, label=BAD_ARGUMENTS_LABEL)
        for tool in read_only[:_MAX_BAD_ARGUMENT_PROBES]
    )
    return calls


def probe(
    target: Any,
    scenarios: Iterable[Scenario] = (),
    *,
    env: tuple[str, ...] = (),
    timeout_s: float = 30.0,
    cwd: str | Path | None = None,
) -> ServerSnapshot:
    """Connect, look, run the scenarios, disconnect, and return what was seen.

    Raises:
        MCPConnectError: When the server cannot be started or reached.
    """
    with MCPSession(target, env=env, timeout_s=timeout_s, cwd=cwd) as session:
        errors: dict[str, str] = {}
        durations: list[float] = []
        tools = _listing(session, "tools", errors, durations)
        resources = _listing(session, "resources", errors, durations)
        prompts = _listing(session, "prompts", errors, durations)
        calls: list[ToolCall] = (
            _probe_calls(session, tools) if "tools" in session.capabilities else []
        )
        for scenario in scenarios:
            calls.extend(
                session.call(scenario.tool, scenario.arguments, label=scenario.name)
                for _ in range(scenario.repeat)
            )
        return ServerSnapshot(
            target=describe_target(target),
            name=session.server_name,
            version=session.server_version,
            protocol_version=session.protocol_version,
            instructions=session.instructions,
            capabilities=session.capabilities,
            tools=tuple(tools),
            resources=tuple(resources),
            prompts=tuple(prompts),
            list_ms=max(durations, default=0.0),
            pagination_loops=tuple(session.pagination_loops),
            listing_errors=errors,
            calls=tuple(calls),
            accesses=tuple(_accesses(session, resources, prompts)),
        )

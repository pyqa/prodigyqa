"""Test MCP servers: contract, conformance, scenarios, latency and tool poisoning in one go.

.. code-block:: bash

    prodigyqa check --mcp "uv run python server.py"
    prodigyqa check --mcp http://localhost:8000/mcp

One connection gives all five gates their evidence (a :class:`ServerSnapshot`),
and the gates are pure functions of it, like the page checks. In tests, the
``mcp_server`` fixture gives you a synchronous :class:`MCPSession`.

Needs the ``mcp`` extra: ``pip install 'prodigyqa[mcp]'``.
"""

from prodigyqa.mcp.checks import (
    check_conformance,
    check_contract,
    check_latency,
    check_scenarios,
    check_server,
    check_tool_poisoning,
    diff_contracts,
    scan_text,
)
from prodigyqa.mcp.probe import probe
from prodigyqa.mcp.scenarios import Scenario, ScenarioError, load_scenarios
from prodigyqa.mcp.session import MCPConnectError, MCPSession, MissingDependencyError
from prodigyqa.mcp.snapshot import ServerSnapshot, ToolCall, ToolInfo

__all__ = [
    "MCPConnectError",
    "MCPSession",
    "MissingDependencyError",
    "Scenario",
    "ScenarioError",
    "ServerSnapshot",
    "ToolCall",
    "ToolInfo",
    "check_conformance",
    "check_contract",
    "check_latency",
    "check_scenarios",
    "check_server",
    "check_tool_poisoning",
    "diff_contracts",
    "load_scenarios",
    "probe",
    "scan_text",
]

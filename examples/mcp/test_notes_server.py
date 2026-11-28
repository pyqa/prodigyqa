"""Plain pytest tests for an MCP server, with the mcp_server fixture.

The server is listed under [mcp] in examples/prodigyqa.toml, so these run with
no options. Add --qa-nfr (or run prodigyqa check --tests examples/mcp) to get
the five MCP gates in the same report.
"""

from __future__ import annotations

from prodigyqa.mcp import MCPSession


def test_search_is_case_insensitive(mcp_server: MCPSession) -> None:
    call = mcp_server.call("search_notes", query="dentist")
    assert call.ok
    assert call.structured == {"result": ["Book the dentist"]}


def test_adding_a_note_makes_it_searchable(mcp_server: MCPSession) -> None:
    count = mcp_server.call("add_note", text="Water the plants").structured["result"]
    assert mcp_server.call("search_notes", query="plants").structured == {
        "result": ["Water the plants"]
    }
    assert count >= 3


def test_every_tool_says_what_it_does(mcp_server: MCPSession) -> None:
    assert all(tool.description for tool in mcp_server.tools())

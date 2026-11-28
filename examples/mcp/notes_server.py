"""A tiny MCP server to test: notes kept in memory, over stdio.

Run it on its own with ``python examples/mcp/notes_server.py``; prodigyqa
starts it for you from ``servers`` in ``examples/prodigyqa.toml``.
"""

from __future__ import annotations

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

server = MCPServer("notes", instructions="Keeps short notes for this session.")
_notes: list[str] = ["Buy milk", "Book the dentist"]


@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def search_notes(query: str) -> list[str]:
    """Return the notes that contain the query, ignoring case."""
    return [note for note in _notes if query.lower() in note.lower()]


@server.tool(annotations=ToolAnnotations(destructive_hint=False))
def add_note(text: str) -> int:
    """Add a note and return how many notes there are now."""
    _notes.append(text)
    return len(_notes)


@server.resource("notes://all")
def all_notes() -> str:
    """Every note, one per line."""
    return "\n".join(_notes)


if __name__ == "__main__":
    server.run()

"""What one probe of an MCP server saw, as plain data.

:class:`ServerSnapshot` is to an MCP server what
:class:`~prodigyqa.nfr.visit.PageVisit` is to a web page: the evidence from
one connection. The checks in :mod:`prodigyqa.mcp.checks` are pure functions of
it, so they run in microseconds in unit tests and never touch a network.

The *contract* is the part of a snapshot a client depends on: tool names,
schemas, descriptions and annotations, resources and prompts. It is what
``prodigyqa`` records as the approved baseline and compares on every run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONTRACT_FORMAT = 1
"""Bumped only if the baseline file layout changes incompatibly."""


@dataclass(frozen=True, slots=True)
class ToolInfo:
    """One tool as the server lists it."""

    name: str
    description: str = ""
    input_schema: Any = None
    output_schema: Any = None
    annotations: dict[str, Any] = field(default_factory=dict)
    """``read_only_hint``, ``destructive_hint`` and friends, unset ones left out."""


@dataclass(frozen=True, slots=True)
class ResourceInfo:
    """One resource as the server lists it."""

    uri: str
    name: str = ""
    description: str = ""
    mime_type: str = ""


@dataclass(frozen=True, slots=True)
class PromptArg:
    """One argument of a prompt."""

    name: str
    description: str = ""
    required: bool = False


@dataclass(frozen=True, slots=True)
class PromptInfo:
    """One prompt as the server lists it."""

    name: str
    description: str = ""
    arguments: tuple[PromptArg, ...] = ()


@dataclass(frozen=True, slots=True)
class ToolCall:
    """The outcome of one ``tools/call``.

    Arguments are deliberately not kept: they are the engineer's test data and
    may hold credentials. ``text`` is the text content the tool returned.
    """

    tool: str
    ok: bool
    """False when the server returned ``isError`` or a protocol error."""
    text: str = ""
    structured: Any = None
    error: str = ""
    """The protocol error message, when the call failed at the protocol level."""
    duration_ms: float = 0.0
    label: str = ""
    """Which scenario or probe made the call, such as ``probe:unknown-tool``."""


@dataclass(frozen=True, slots=True)
class Access:
    """A ``resources/read`` or ``prompts/get`` the probe made, and whether it worked."""

    kind: str
    """``"resource"`` or ``"prompt"``."""
    name: str
    ok: bool
    error: str = ""


@dataclass(frozen=True, slots=True)
class ServerSnapshot:
    """Everything one connection to an MCP server showed.

    Attributes:
        target: How the server was reached: a URL, a command, or ``"in-process"``.
        name: ``serverInfo.name`` from ``initialize``.
        capabilities: Capability names the server declared (``tools``, ...).
        list_ms: The slowest ``*/list`` round trip, in milliseconds.
        pagination_loops: List methods whose ``nextCursor`` repeated.
        listing_errors: List methods that failed, with the error.
        calls: Every tool call the probe and the scenarios made.
        accesses: Resource reads and prompt gets the probe made.
    """

    target: str
    name: str = ""
    version: str = ""
    protocol_version: str = ""
    instructions: str = ""
    capabilities: frozenset[str] = frozenset()
    tools: tuple[ToolInfo, ...] = ()
    resources: tuple[ResourceInfo, ...] = ()
    prompts: tuple[PromptInfo, ...] = ()
    list_ms: float = 0.0
    pagination_loops: tuple[str, ...] = ()
    listing_errors: dict[str, str] = field(default_factory=dict)
    calls: tuple[ToolCall, ...] = ()
    accesses: tuple[Access, ...] = ()

    @property
    def label(self) -> str:
        """A short name for reports: the server's own name, else the target."""
        return self.name or self.target

    def tool(self, name: str) -> ToolInfo | None:
        """Return the tool called ``name``, if the server lists one."""
        return next((t for t in self.tools if t.name == name), None)

    def contract(self) -> dict[str, Any]:
        """The parts a client depends on, as stable JSON-ready data."""
        return {
            "format": CONTRACT_FORMAT,
            "server": self.name,
            "tools": {
                t.name: {
                    "description": t.description,
                    "input_schema": t.input_schema,
                    "output_schema": t.output_schema,
                    "annotations": t.annotations,
                }
                for t in self.tools
            },
            "resources": {
                r.uri: {"name": r.name, "description": r.description, "mime_type": r.mime_type}
                for r in self.resources
            },
            "prompts": {
                p.name: {
                    "description": p.description,
                    "arguments": {
                        a.name: {"description": a.description, "required": a.required}
                        for a in p.arguments
                    },
                }
                for p in self.prompts
            },
        }


def contract_path(directory: str | Path, snapshot: ServerSnapshot) -> Path:
    """Where the approved contract for this server lives: ``DIR/<server-name>.json``."""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", snapshot.label).strip("-.") or "server"
    return Path(directory) / f"{slug}.json"


def write_contract(path: Path, contract: dict[str, Any]) -> None:
    """Write a contract with sorted keys, so diffs in review stay small."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(contract, indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


def read_contract(path: Path) -> dict[str, Any] | None:
    """Read an approved contract, or return None when there is none yet."""
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        msg = f"{path} is not an MCP contract (expected a JSON object)."
        raise ValueError(msg)
    if int(data.get("format", CONTRACT_FORMAT)) > CONTRACT_FORMAT:
        msg = f"{path} was written by a newer prodigyqa. Upgrade prodigyqa to read it."
        raise ValueError(msg)
    return data

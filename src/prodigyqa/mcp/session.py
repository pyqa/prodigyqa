"""A small synchronous client for MCP servers, for tests and for the probe.

The official MCP Python SDK is async. Tests are easier to read without
``async``/``await``, so :class:`MCPSession` runs the SDK's ``Client`` on a
background event loop (an anyio blocking portal) and exposes plain methods:

.. code-block:: python

    with MCPSession("uv run python server.py") as server:
        call = server.call("add", a=2, b=2)
        assert call.ok and call.structured == {"result": 4}

A target is a URL (Streamable HTTP), a command line (stdio), or a server
object such as ``mcp.server.MCPServer`` for in-process tests.
"""

from __future__ import annotations

import os
import shlex
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Self

from prodigyqa.mcp.snapshot import PromptArg, PromptInfo, ResourceInfo, ToolCall, ToolInfo

if TYPE_CHECKING:
    from types import TracebackType

    from anyio.from_thread import BlockingPortal
    from mcp import Client

_MAX_PAGES = 100
_LOG_LINES = 15


class MCPConnectError(RuntimeError):
    """The server could not be started or reached. The message says why."""


class MissingDependencyError(ImportError):
    """The ``mcp`` extra is not installed."""


def require_sdk() -> None:
    """Raise :class:`MissingDependencyError` with the install command if the SDK is missing."""
    try:
        import mcp  # noqa: F401
    except ImportError as exc:
        msg = "MCP testing needs the mcp extra: pip install 'prodigyqa[mcp]'"
        raise MissingDependencyError(msg) from exc


def _leaf(exc: BaseException) -> BaseException:
    """The first real error inside nested exception groups."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def describe_target(target: Any) -> str:
    """How a target reads in a report."""
    return target if isinstance(target, str) else "in-process"


def split_command(command: str) -> list[str]:
    """Split a command line the way the platform's shell would.

    On Windows, ``shlex`` in non-POSIX mode keeps backslashes in paths but
    also keeps the quotes around a quoted path, which then names no file. We
    take those quotes off.
    """
    if os.name != "nt":
        return shlex.split(command)
    parts = shlex.split(command, posix=False)
    return [p[1:-1] if len(p) > 1 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


def parse_target(target: Any, env: tuple[str, ...] = (), cwd: str | Path | None = None) -> Any:
    """Turn a target into what the SDK's ``Client`` takes.

    Args:
        target: A ``http(s)://`` URL, a command line, or a server object.
        env: Names of environment variables to pass to a stdio server, on top
            of the SDK's safe defaults (``PATH``, ``HOME`` and the like). Only
            names go in config; the values come from your environment.
        cwd: Where a stdio server's command runs. Defaults to the current directory.
    """
    if not isinstance(target, str):
        return target
    if target.startswith(("http://", "https://")):
        return target
    from mcp import StdioServerParameters
    from mcp.client.stdio import get_default_environment

    parts = split_command(target)
    if not parts:
        msg = "The MCP target is empty. Give a URL or a command, like 'uv run server.py'."
        raise MCPConnectError(msg)
    environment = get_default_environment()
    environment.update({name: os.environ[name] for name in env if name in os.environ})
    return StdioServerParameters(command=parts[0], args=parts[1:], env=environment, cwd=cwd)


def _tool(tool: Any) -> ToolInfo:
    annotations = tool.annotations.model_dump(exclude_none=True) if tool.annotations else {}
    return ToolInfo(
        name=tool.name,
        description=tool.description or "",
        input_schema=tool.input_schema,
        output_schema=tool.output_schema,
        annotations=annotations,
    )


def _text(result: Any) -> str:
    return "\n".join(
        str(block.text) for block in result.content if getattr(block, "type", "") == "text"
    )


class MCPSession:
    """One connection to an MCP server, with synchronous methods.

    Use it as a context manager. Every listing bypasses the SDK's cache, so a
    test always sees what the server says now.
    """

    def __init__(
        self,
        target: Any,
        *,
        env: tuple[str, ...] = (),
        timeout_s: float = 30.0,
        cwd: str | Path | None = None,
    ) -> None:
        self.target = target
        self._env = env
        self._cwd = cwd
        self._timeout_s = timeout_s
        self._stack: ExitStack | None = None
        self._portal: BlockingPortal | None = None
        self._client: Client | None = None
        self._log: IO[str] | None = None
        self.pagination_loops: list[str] = []

    def __enter__(self) -> Self:
        require_sdk()
        from anyio.from_thread import start_blocking_portal
        from mcp import Client, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = parse_target(self.target, self._env, self._cwd)
        stack = ExitStack()
        # A stdio server's stderr goes to a file, not the terminal: the probe's
        # deliberate bad calls make servers log errors that aren't problems. The
        # log is shown when the server fails to start, and by server_log().
        self._log = stack.enter_context(
            tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        )
        if isinstance(params, StdioServerParameters):
            params = stdio_client(params, errlog=self._log)
        try:
            portal = stack.enter_context(start_blocking_portal())
            client = Client(params, read_timeout_seconds=self._timeout_s)
            self._client = stack.enter_context(portal.wrap_async_context_manager(client))
        except BaseException as exc:
            log = self.server_log().strip().splitlines()[-_LOG_LINES:]
            stack.close()
            if isinstance(exc, KeyboardInterrupt):
                raise
            leaf = _leaf(exc)
            where = describe_target(self.target)
            msg = f"Could not connect to the MCP server ({where}): {type(leaf).__name__}: {leaf}"
            if log:
                msg += "\nThe server wrote:\n  " + "\n  ".join(log)
            raise MCPConnectError(msg) from exc
        self._stack, self._portal = stack, portal
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._stack is not None:
            self._stack.close()
        self._stack = self._portal = self._client = None

    def server_log(self) -> str:
        """What a stdio server has written to stderr so far, for debugging it."""
        if self._log is None or self._log.closed:
            return ""
        self._log.flush()
        self._log.seek(0)
        text = self._log.read()
        self._log.seek(0, os.SEEK_END)
        return text

    @property
    def client(self) -> Client:
        """The SDK client, for anything this wrapper does not cover."""
        if self._client is None:
            msg = "Use MCPSession as a context manager: with MCPSession(target) as server: ..."
            raise RuntimeError(msg)
        return self._client

    def run(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run one SDK coroutine method, such as ``client.list_tools``, and return its result."""
        assert self._portal is not None, "not connected"  # noqa: S101 - client property checked first
        return self._portal.call(lambda: fn(*args, **kwargs))

    # -- server facts ---------------------------------------------------------

    @property
    def server_name(self) -> str:
        """``serverInfo.name`` from ``initialize``."""
        info = self.client.server_info
        return str(info.name or "") if info else ""

    @property
    def server_version(self) -> str:
        """``serverInfo.version`` from ``initialize``."""
        info = self.client.server_info
        return str(info.version or "") if info else ""

    @property
    def protocol_version(self) -> str:
        """The protocol version the server agreed to."""
        return str(self.client.protocol_version or "")

    @property
    def instructions(self) -> str:
        """The server's ``instructions``, which clients often put in the model's prompt."""
        return str(self.client.instructions or "")

    @property
    def capabilities(self) -> frozenset[str]:
        """The capability names the server declared."""
        caps = self.client.server_capabilities
        return frozenset(k for k, v in caps.model_dump().items() if v is not None)

    # -- listings ---------------------------------------------------------------

    def _pages(self, method: str, attr: str) -> list[Any]:
        fn = getattr(self.client, method)
        items: list[Any] = []
        seen: set[str] = set()
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            page = self.run(fn, cursor=cursor, cache_mode="bypass")
            items.extend(getattr(page, attr))
            cursor = page.next_cursor
            if not cursor:
                return items
            if cursor in seen:
                self.pagination_loops.append(method)
                return items
            seen.add(cursor)
        self.pagination_loops.append(method)
        return items

    def tools(self) -> list[ToolInfo]:
        """Every tool, across all pages."""
        return [_tool(t) for t in self._pages("list_tools", "tools")]

    def resources(self) -> list[ResourceInfo]:
        """Every resource, across all pages."""
        return [
            ResourceInfo(
                uri=str(r.uri),
                name=r.name or "",
                description=r.description or "",
                mime_type=r.mime_type or "",
            )
            for r in self._pages("list_resources", "resources")
        ]

    def prompts(self) -> list[PromptInfo]:
        """Every prompt, across all pages."""
        return [
            PromptInfo(
                name=p.name,
                description=p.description or "",
                arguments=tuple(
                    PromptArg(a.name, a.description or "", bool(a.required))
                    for a in p.arguments or ()
                ),
            )
            for p in self._pages("list_prompts", "prompts")
        ]

    # -- calls --------------------------------------------------------------------

    def call(
        self,
        tool: str,
        arguments: dict[str, Any] | None = None,
        /,
        *,
        label: str = "",
        **kwargs: Any,
    ) -> ToolCall:
        """Call a tool and return what happened. Never raises for a tool error.

        Pass arguments as a dict, as keywords, or both:
        ``server.call("add", a=2, b=2)``.
        """
        from mcp import MCPError

        args = {**(arguments or {}), **kwargs}
        started = time.perf_counter()
        try:
            result = self.run(self.client.call_tool, tool, args)
        except MCPError as exc:
            took = (time.perf_counter() - started) * 1000
            return ToolCall(tool, ok=False, error=str(exc), duration_ms=took, label=label)
        took = (time.perf_counter() - started) * 1000
        return ToolCall(
            tool,
            ok=not result.is_error,
            text=_text(result),
            structured=result.structured_content,
            duration_ms=took,
            label=label,
        )

    def read(self, uri: str) -> str:
        """Read a resource and return its text contents joined together."""
        result = self.run(self.client.read_resource, uri)
        return "\n".join(str(c.text) for c in result.contents if hasattr(c, "text"))

    def prompt(self, name: str, **arguments: str) -> list[str]:
        """Get a prompt and return the text of each message."""
        result = self.run(self.client.get_prompt, name, arguments or None)
        return [str(getattr(m.content, "text", "")) for m in result.messages]

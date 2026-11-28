"""Project settings for prodigyqa, read from ``pyproject.toml`` or ``prodigyqa.toml``.

Everything has a default, so most projects need no config at all. When you do
need one, it lives next to your other tool settings:

.. code-block:: toml

    [tool.prodigyqa]
    urls = ["https://staging.example.com/"]
    profile = "release"

    [tool.prodigyqa.thresholds]
    lcp_ms = 3000

    [tool.prodigyqa.mcp]
    servers = ["uv run python server.py"]

A ``prodigyqa.toml`` file takes the same keys without the ``[tool.prodigyqa]``
prefix, and wins over ``pyproject.toml`` when both exist.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prodigyqa.nfr.checks import Thresholds

_KEYS = {"urls", "profile", "report", "thresholds", "locators", "mcp"}
_MCP_KEYS = {"servers", "scenarios", "contracts", "env", "ignore"}
DEFAULT_SCENARIOS = "mcp-scenarios.toml"


class ConfigError(ValueError):
    """The config file has a mistake. The message says where and how to fix it."""


@dataclass(frozen=True, slots=True)
class MCPConfig:
    """Settings for MCP server testing, from ``[tool.prodigyqa.mcp]``.

    Attributes:
        servers: Targets to check: URLs or command lines.
        scenarios: The scenario file. Defaults to ``mcp-scenarios.toml`` when it exists.
        contracts: Directory for approved contracts, one JSON file per server.
        env: Names of environment variables a stdio server needs, beyond the
            safe defaults. Values come from your environment, never from config.
        ignore: Tool-poisoning rule ids to leave out, for a known false positive.
    """

    servers: tuple[str, ...] = ()
    scenarios: str = ""
    contracts: str = "prodigyqa-contracts"
    env: tuple[str, ...] = ()
    ignore: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Config:
    """Settings after defaults are applied."""

    urls: tuple[str, ...] = ()
    profile: str = "default"
    report: str = "prodigyqa-report"
    thresholds: Thresholds = field(default_factory=Thresholds)
    locators: tuple[str, ...] = ()
    mcp: MCPConfig = field(default_factory=MCPConfig)
    source: Path | None = None

    @property
    def base(self) -> Path:
        """The directory relative paths in the config are read from."""
        return self.source.parent if self.source else Path.cwd()

    def scenario_file(self) -> Path | None:
        """The MCP scenario file to use, or None when there isn't one."""
        if self.mcp.scenarios:
            return self.base / self.mcp.scenarios
        default = self.base / DEFAULT_SCENARIOS
        return default if default.is_file() else None


def _table(path: Path) -> dict[str, Any] | None:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path}: {exc}"
        raise ConfigError(msg) from exc
    if path.name == "pyproject.toml":
        table = data.get("tool", {}).get("prodigyqa")
        return table if isinstance(table, dict) else None
    return data


def find_config_file(start: Path) -> Path | None:
    """Return the nearest ``prodigyqa.toml`` or ``pyproject.toml`` with a prodigyqa table."""
    for directory in (start, *start.parents):
        own = directory / "prodigyqa.toml"
        if own.is_file():
            return own
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file() and _table(pyproject) is not None:
            return pyproject
    return None


def _strings(value: Any, key: str, path: Path) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(value)
    msg = f"{path}: {key} must be a string or a list of strings."
    raise ConfigError(msg)


def _mcp(raw: Any, path: Path) -> MCPConfig:
    if not isinstance(raw, dict):
        msg = f"{path}: mcp must be a table, like [tool.prodigyqa.mcp]."
        raise ConfigError(msg)
    unknown = sorted(set(raw) - _MCP_KEYS)
    if unknown:
        msg = (
            f"{path}: unknown mcp key(s) {', '.join(unknown)}. "
            f"Valid keys: {', '.join(sorted(_MCP_KEYS))}."
        )
        raise ConfigError(msg)
    return MCPConfig(
        servers=_strings(raw.get("servers", []), "mcp.servers", path),
        scenarios=str(raw.get("scenarios", "")),
        contracts=str(raw.get("contracts", "prodigyqa-contracts")),
        env=_strings(raw.get("env", []), "mcp.env", path),
        ignore=_strings(raw.get("ignore", []), "mcp.ignore", path),
    )


def load_config(start: Path | None = None) -> Config:
    """Load the nearest config, or the defaults when there is none."""
    path = find_config_file((start or Path.cwd()).resolve())
    if path is None:
        return Config()
    table = _table(path) or {}
    unknown = sorted(set(table) - _KEYS)
    if unknown:
        msg = (
            f"{path}: unknown key(s) {', '.join(unknown)}. Valid keys: {', '.join(sorted(_KEYS))}."
        )
        raise ConfigError(msg)
    profile = table.get("profile", "default")
    if profile not in ("default", "release"):
        msg = f"{path}: profile must be 'default' or 'release', got {profile!r}."
        raise ConfigError(msg)
    raw_thresholds = table.get("thresholds", {})
    if not isinstance(raw_thresholds, dict):
        msg = f"{path}: thresholds must be a table."
        raise ConfigError(msg)
    try:
        thresholds = Thresholds.from_mapping(raw_thresholds)
    except (TypeError, ValueError) as exc:
        msg = f"{path}: {exc}"
        raise ConfigError(msg) from exc
    return Config(
        urls=_strings(table.get("urls", []), "urls", path),
        profile=str(profile),
        report=str(table.get("report", "prodigyqa-report")),
        thresholds=thresholds,
        locators=_strings(table.get("locators", []), "locators", path),
        mcp=_mcp(table.get("mcp", {}), path),
        source=path,
    )

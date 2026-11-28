"""Project settings for prodigyqa, read from ``pyproject.toml`` or ``prodigyqa.toml``.

Everything has a default, so most projects need no config at all. When you do
need one, it lives next to your other tool settings:

.. code-block:: toml

    [tool.prodigyqa]
    urls = ["https://staging.example.com/"]
    profile = "release"

    [tool.prodigyqa.thresholds]
    lcp_ms = 3000

A ``prodigyqa.toml`` file takes the same keys without the ``[tool.prodigyqa]``
prefix, and wins over ``pyproject.toml`` when both exist.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from prodigyqa.nfr.checks import Thresholds

_KEYS = {"urls", "profile", "report", "thresholds", "locators"}


class ConfigError(ValueError):
    """The config file has a mistake. The message says where and how to fix it."""


@dataclass(frozen=True, slots=True)
class Config:
    """Settings after defaults are applied."""

    urls: tuple[str, ...] = ()
    profile: str = "default"
    report: str = "prodigyqa-report"
    thresholds: Thresholds = field(default_factory=Thresholds)
    locators: tuple[str, ...] = ()
    source: Path | None = None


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
        source=path,
    )

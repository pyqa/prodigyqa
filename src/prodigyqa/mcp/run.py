"""Check MCP servers end to end: probe each one, then run the five gates."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from prodigyqa.mcp.checks import check_server, unreachable
from prodigyqa.mcp.probe import probe
from prodigyqa.mcp.scenarios import load_scenarios
from prodigyqa.mcp.session import MCPConnectError, describe_target

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from prodigyqa.config import Config
    from prodigyqa.results import CheckResult


def check_targets(
    targets: Iterable[Any],
    config: Config,
    *,
    update_contract: bool = False,
    cwd: Path | None = None,
) -> list[CheckResult]:
    """Probe every target and return all their check results.

    A server that can't be reached gives one errored result instead of five,
    and the others are still checked. Commands run in ``cwd``, which callers
    set to the config file's directory for servers listed there.

    Raises:
        ScenarioError: When the scenario file has a mistake.
        MissingDependencyError: When the ``mcp`` extra is not installed.
    """
    file = config.scenario_file()
    scenarios = load_scenarios(file) if file else []
    contracts = config.base / config.mcp.contracts
    results: list[CheckResult] = []
    for target in targets:
        try:
            snapshot = probe(target, scenarios, env=config.mcp.env, cwd=cwd)
        except MCPConnectError as exc:
            results.append(unreachable(describe_target(target), exc))
            continue
        results.extend(
            check_server(
                snapshot,
                scenarios=scenarios,
                contracts_dir=contracts,
                update_contract=update_contract,
                limits=config.thresholds,
                ignore=config.mcp.ignore,
            )
        )
    return results

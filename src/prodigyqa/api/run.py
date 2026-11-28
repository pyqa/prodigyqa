"""Fuzz an API from its OpenAPI or GraphQL spec with Schemathesis.

Schemathesis runs as its own process through its documented command line,
the interface its project keeps stable, and prodigyqa reads the JSON and JUnit
reports it writes. See ADR 0014.

Two things keep the run safe by default:

- Only ``GET``, ``HEAD`` and ``OPTIONS`` are sent unless the config allows more,
  so fuzzing a shared environment never creates, changes or deletes data.
- Header values are passed in a temporary Schemathesis config file with
  ``${NAME}`` placeholders, never on the command line, so a token stays out of
  the process list and out of the reports.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from prodigyqa.api.checks import FUZZ, api_checks
from prodigyqa.executor import run_command
from prodigyqa.results import Category, CheckResult, Status

if TYPE_CHECKING:
    from collections.abc import Mapping

    from prodigyqa.config import APIConfig
    from prodigyqa.nfr.checks import Thresholds

INSTALL_HINT = "API fuzzing needs the api extra: pip install 'prodigyqa[api]'"
_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_GRACE_S = 60.0
_DEFAULT_LIMIT_S = 600.0


def _is_url(spec: str) -> bool:
    return spec.startswith(("http://", "https://"))


def missing_variables(headers: tuple[tuple[str, str], ...], env: Mapping[str, str]) -> list[str]:
    """The ``${NAME}`` placeholders in the headers that the environment doesn't set."""
    names = {m[1] for _, value in headers for m in _PLACEHOLDER.finditer(value)}
    return sorted(name for name in names if not env.get(name))


def _toml_string(value: str) -> str:
    # A JSON string is a valid TOML basic string for the characters headers use.
    return json.dumps(value, ensure_ascii=False)


def write_settings(headers: tuple[tuple[str, str], ...], folder: Path) -> Path | None:
    """Write the headers to a Schemathesis config file, keeping ``${NAME}`` as written.

    Schemathesis reads the value of each placeholder from the environment
    itself, so the secret is never in a file or an argument.
    """
    if not headers:
        return None
    pairs = ", ".join(f"{_toml_string(name)} = {_toml_string(value)}" for name, value in headers)
    path = folder / "schemathesis.toml"
    path.write_text(f"headers = {{ {pairs} }}\n", encoding="utf-8")
    return path


def command(
    spec: str,
    settings: APIConfig,
    limits: Thresholds,
    folder: Path,
    *,
    python: str = sys.executable,
) -> list[str]:
    """The Schemathesis command for one spec, writing its reports into ``folder``."""
    argv = [python, "-m", "schemathesis.cli", "--no-color"]
    config_file = write_settings(settings.headers, folder)
    if config_file:
        argv += ["--config-file", str(config_file)]
    argv += ["run", spec]
    if settings.app:
        argv += ["--app", settings.app]
    elif settings.base_url:
        argv += ["--url", settings.base_url]
    if not settings.all_methods:
        # One filter for all of them, so methods the spec doesn't use aren't reported as unmatched.
        methods = "|".join(re.escape(m) for m in settings.methods)
        argv += ["--include-method-regex", f"(?i)^({methods})$"]
    # Keep testing an operation after its first failure, so one run shows every problem.
    argv += ["--max-examples", str(settings.examples), "--continue-on-failure"]
    if settings.max_time_s:
        argv += ["--max-time", f"{settings.max_time_s:g}"]
    argv += [
        "--max-response-time",
        f"{limits.api_response_ms / 1000:g}",
        "--report",
        "json,junit",
        "--report-json-path",
        str(folder / "run.json"),
        "--report-junit-path",
        str(folder / "junit.xml"),
    ]
    return argv


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _errored(target: str, message: str, hint: str = "") -> list[CheckResult]:
    return [
        CheckResult(
            FUZZ, Category.RELIABILITY, Status.ERRORED, target=target, message=message, hint=hint
        )
    ]


def fuzz_spec(
    spec: str,
    settings: APIConfig,
    limits: Thresholds,
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
) -> list[CheckResult]:
    """Fuzz one spec and return the API checks, or one errored check saying why it couldn't.

    A spec that is neither a URL nor, with ``app`` set, a path on the app, is a
    file relative to ``cwd``.
    """
    if importlib.util.find_spec("schemathesis") is None:
        return _errored(spec, "Schemathesis is not installed.", INSTALL_HINT)
    environment = dict(os.environ if env is None else env)
    missing = missing_variables(settings.headers, environment)
    if missing:
        return _errored(
            spec,
            f"The headers use {', '.join(missing)}, which your environment doesn't set.",
            "Set them before the run, for example in your CI secrets.",
        )
    if not _is_url(spec) and not settings.app:
        path = cwd / spec
        if not path.is_file():
            return _errored(spec, f"The spec {path} doesn't exist.", "Give a URL or a file path.")
        if not settings.base_url:
            return _errored(
                spec,
                "The spec is a file, so prodigyqa needs to know where the API is.",
                'Set base_url in [tool.prodigyqa.api], like "http://localhost:8000".',
            )
        spec = str(path)
    # The app is imported by name, so the project folder has to be importable.
    pythonpath = os.pathsep.join(filter(None, [str(cwd), environment.get("PYTHONPATH", "")]))
    with tempfile.TemporaryDirectory(prefix="prodigyqa-api-") as tmp:
        folder = Path(tmp)
        limit = settings.max_time_s + _GRACE_S if settings.max_time_s else _DEFAULT_LIMIT_S
        ran = run_command(
            command(spec, settings, limits, folder),
            cwd=cwd,
            env={**environment, "PYTHONPATH": pythonpath},
            timeout_s=limit,
        )
        if ran.timed_out:
            return _errored(
                spec,
                f"Fuzzing was stopped after {limit:g} s.",
                "Lower examples in [tool.prodigyqa.api], or set max_time_s to cap the run.",
            )
        text = _read(folder / "run.json")
        report: dict[str, Any] | None = json.loads(text) if text else None
        results = api_checks(
            spec,
            report,
            _read(folder / "junit.xml"),
            ignore=settings.ignore,
            output=ran.output,
        )
    for result in results:
        result.duration_s = ran.duration_s
    return results


def check_apis(
    specs: list[str],
    settings: APIConfig,
    limits: Thresholds,
    *,
    cwd: Path,
) -> list[CheckResult]:
    """Fuzz every spec, one after another, and return all their checks."""
    results: list[CheckResult] = []
    for spec in specs:
        results.extend(fuzz_spec(spec, settings, limits, cwd=cwd))
    return results

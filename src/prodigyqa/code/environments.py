"""``environment-isolation``: config for a test environment never points at live.

When a development, test or staging config names a production host, a test
run can write to real customer data, and a credential shared across
environments turns one leak into a production incident. This check reads the
config files of every non-live environment and flags values that point at a
live one.

A file is for a non-live environment when its path names one: ``dev``,
``test``, ``qa``, ``staging``, ``local``, ``sandbox`` and the like
(``config/staging.yaml``, ``.env.test``, ``deploy/dev/values.yaml``).

Live is recognised two ways:

- By name (warns): a host or URL with ``prod`` or ``production`` as one of its
  parts, like ``db.prod.example.com`` or ``https://api-production.example.com``.
- By your own list (fails): set ``live_markers`` under
  ``[tool.prodigyqa.code]`` to strings that only live settings contain, such as
  your production hostnames or account ids. Then any non-live file that
  contains one fails the check.
"""

from __future__ import annotations

import re
from pathlib import Path

from prodigyqa.code._common import result
from prodigyqa.code.files import read_text
from prodigyqa.results import Category, CheckResult, Finding, Severity

NAME = "environment-isolation"
NON_LIVE = frozenset(
    {
        "dev",
        "develop",
        "development",
        "test",
        "tests",
        "testing",
        "qa",
        "stage",
        "staging",
        "stg",
        "local",
        "sandbox",
        "uat",
        "ci",
        "preprod",
        "nonprod",
        "e2e",
    }
)
_LIVE_PARTS = frozenset({"prod", "production", "prd"})
_CONFIG_SUFFIXES = frozenset(
    {".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".conf", ".env", ".properties", ".tfvars"}
)
_SPLIT = re.compile(r"[/\\._-]+")
_ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*://)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?\S*")
_COMMENT = ("#", "//", ";")


def environment_of(path: Path) -> str | None:
    """The non-live environment a config file is for, or None."""
    name = path.as_posix().lower()
    is_env_file = path.name.lower().startswith(".env")
    if not is_env_file and path.suffix.lower() not in _CONFIG_SUFFIXES:
        return None
    for part in _SPLIT.split(name):
        if part in NON_LIVE:
            return part
    return None


def _live_by_name(value: str) -> bool:
    host = value.split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
    return any(part in _LIVE_PARTS for part in re.split(r"[.:-]+", host.lower()))


def scan(name: str, text: str, markers: tuple[str, ...]) -> list[Finding]:
    """The lines of one non-live config file that point at a live environment."""
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith(_COMMENT):
            continue
        marker = next((m for m in markers if m and m in line), None)
        if marker:
            found.append(
                Finding(
                    "live-setting",
                    f"Contains {marker!r}, which you listed as a live setting.",
                    Severity.SERIOUS,
                    hint="Point it at the environment's own resource, with its own credentials.",
                    where=f"{name}:{number}",
                )
            )
            continue
        # Look at the value, so a key like prod.db.url in a staging file isn't flagged.
        value = re.split(r"=|:\s", line, maxsplit=1)[-1]
        for address in _ADDRESS.findall(value):
            if _live_by_name(address):
                host = address.split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
                found.append(
                    Finding(
                        "live-host",
                        f"Points at {host}, which looks like production.",
                        Severity.MODERATE,
                        hint=(
                            "Use the environment's own host. If this one is right, add it to "
                            "ignore_hosts under [tool.prodigyqa.code]."
                        ),
                        where=f"{name}:{number}",
                    )
                )
                break
    return found


def check_environments(
    root: Path,
    files: list[Path],
    *,
    markers: tuple[str, ...] = (),
    ignore_hosts: tuple[str, ...] = (),
    ignore: tuple[str, ...] = (),
) -> list[CheckResult]:
    """Check every non-live config file. Skipped when the project has none."""
    picked = [path for path in files if environment_of(path)]
    if not picked:
        return []
    findings: list[Finding] = []
    for path in picked:
        text = read_text(root / path)
        if text is not None:
            findings += scan(path.as_posix(), text, markers)
    findings = [
        f
        for f in findings
        if f.rule not in ignore
        and not (f.rule == "live-host" and any(host in f.message for host in ignore_hosts))
    ]
    return [
        result(
            NAME,
            Category.SECURITY,
            findings,
            target=str(root),
            passed=f"None of the {len(picked)} non-live config file(s) points at production.",
            problem="live setting(s) in non-live config",
            hint="Give each environment its own hosts and credentials, never production's.",
            files=len(picked),
        )
    ]

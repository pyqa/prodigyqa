"""``dependency-vulnerabilities``: no locked dependency has a known vulnerability.

The check reads the lock files in the project, which pin every package down to
the transitive ones, and asks the OSV database (https://osv.dev, run by Google
and fed by GitHub, PyPA, npm, RustSec and others) about each pinned version.
It needs no extra tool: one batch request covers the whole project.

Lock files read:

=======================  ==========
File                     Ecosystem
=======================  ==========
``uv.lock``              PyPI
``poetry.lock``          PyPI
``pylock.toml``          PyPI
``requirements*.txt``    PyPI (pinned ``==`` lines only)
``package-lock.json``    npm
``Cargo.lock``           crates.io
=======================  ==========

A vulnerability rated high or critical fails the check; lower ones warn. Each
finding names the package, the version, the fixed version when there is one
and a link to the advisory. Only the package names and versions are sent to
OSV, never your code.
"""

from __future__ import annotations

import json
import re
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prodigyqa.code._common import result
from prodigyqa.code.files import read_text
from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

NAME = "dependency-vulnerabilities"
OSV = "https://api.osv.dev/v1"
_BATCH = 1000
_TIMEOUT_S = 30.0
_SEVERITY = {
    "CRITICAL": Severity.CRITICAL,
    "HIGH": Severity.SERIOUS,
    "MODERATE": Severity.MODERATE,
    "MEDIUM": Severity.MODERATE,
    "LOW": Severity.MINOR,
}
_LOCAL = {"editable", "virtual", "path", "directory"}
_PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([^\s;#,\\]+)")

Fetch = Callable[[str, dict[str, Any] | None], Any]
"""Send a request to OSV: a GET when the body is None, else a POST of JSON."""


@dataclass(frozen=True)
class Package:
    """One pinned dependency and the lock file that pins it."""

    ecosystem: str
    name: str
    version: str
    source: str

    def __post_init__(self) -> None:
        # PyPI names compare as PEP 503 says: Jinja2, jinja2 and jinja_2 are one package.
        if self.ecosystem == "PyPI":
            object.__setattr__(self, "name", re.sub(r"[-_.]+", "-", self.name).lower())


def _toml_packages(text: str, key: str) -> list[dict[str, Any]]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    items = data.get(key) or []
    return [item for item in items if isinstance(item, dict)]


def _uv(text: str, source: str) -> list[Package]:
    found = []
    for item in _toml_packages(text, "package"):
        origin = item.get("source") or {}
        # The project itself and local paths aren't published, so OSV has nothing on them.
        if isinstance(origin, dict) and (
            {"editable", "virtual", "path", "directory"} & set(origin)
        ):
            continue
        if item.get("name") and item.get("version"):
            found.append(Package("PyPI", str(item["name"]), str(item["version"]), source))
    return found


def _poetry(text: str, source: str) -> list[Package]:
    return [
        Package("PyPI", str(i["name"]), str(i["version"]), source)
        for i in _toml_packages(text, "package")
        if i.get("name") and i.get("version") and (i.get("source") or {}).get("type") != "directory"
    ]


def _pylock(text: str, source: str) -> list[Package]:
    return [
        Package("PyPI", str(i["name"]), str(i["version"]), source)
        for i in _toml_packages(text, "packages")
        if i.get("name") and i.get("version")
    ]


def _cargo(text: str, source: str) -> list[Package]:
    return [
        Package("crates.io", str(i["name"]), str(i["version"]), source)
        for i in _toml_packages(text, "package")
        if i.get("name") and i.get("version") and str(i.get("source", "")).startswith("registry+")
    ]


def _requirements(text: str, source: str) -> list[Package]:
    return [
        Package("PyPI", m[1], m[2], source) for line in text.splitlines() if (m := _PIN.match(line))
    ]


def _npm(text: str, source: str) -> list[Package]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    found: list[Package] = []
    packages = data.get("packages")
    if isinstance(packages, dict):
        for where, item in packages.items():
            if (
                not where
                or not isinstance(item, dict)
                or item.get("link")
                or not item.get("version")
            ):
                continue
            name = item.get("name") or where.rsplit("node_modules/", 1)[-1]
            found.append(Package("npm", str(name), str(item["version"]), source))
        return found

    def walk(deps: Any) -> None:  # lockfileVersion 1
        if not isinstance(deps, dict):
            return
        for name, item in deps.items():
            if isinstance(item, dict) and item.get("version"):
                found.append(Package("npm", str(name), str(item["version"]), source))
                walk(item.get("dependencies"))

    walk(data.get("dependencies"))
    return found


def lock_reader(path: Path) -> Callable[[str, str], list[Package]] | None:
    """The reader for a lock file, or None when the file isn't one."""
    name = path.name.lower()
    if name == "uv.lock":
        return _uv
    if name == "poetry.lock":
        return _poetry
    if name == "pylock.toml" or (name.startswith("pylock.") and name.endswith(".toml")):
        return _pylock
    if name == "cargo.lock":
        return _cargo
    if name == "package-lock.json":
        return _npm
    if name.startswith("requirements") and name.endswith(".txt"):
        return _requirements
    return None


def locked_packages(root: Path, files: list[Path]) -> tuple[list[Package], list[str]]:
    """Every pinned package in the project's lock files, and the lock files read."""
    packages: dict[tuple[str, str, str], Package] = {}
    read: list[str] = []
    for path in files:
        reader = lock_reader(path)
        if reader is None:
            continue
        text = read_text(root / path)
        if text is None:
            continue
        read.append(path.as_posix())
        for package in reader(text, path.as_posix()):
            packages.setdefault((package.ecosystem, package.name.lower(), package.version), package)
    return list(packages.values()), read


def http_fetch(url: str, body: dict[str, Any] | None) -> Any:
    """Call the OSV API and return its JSON."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(  # noqa: S310 - a fixed https URL
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "prodigyqa"},
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:  # noqa: S310
        return json.load(response)


def _severity(vuln: dict[str, Any]) -> Severity:
    rated = str((vuln.get("database_specific") or {}).get("severity", "")).upper()
    if rated in _SEVERITY:
        return _SEVERITY[rated]
    for affected in vuln.get("affected") or []:
        rated = str((affected.get("ecosystem_specific") or {}).get("severity", "")).upper()
        if rated in _SEVERITY:
            return _SEVERITY[rated]
    return Severity.MODERATE


def _fixed(vuln: dict[str, Any], package: Package) -> str:
    for affected in vuln.get("affected") or []:
        info = affected.get("package") or {}
        if str(info.get("name", "")).lower() != package.name.lower():
            continue
        for span in affected.get("ranges") or []:
            for event in span.get("events") or []:
                if event.get("fixed"):
                    return str(event["fixed"])
    return ""


def query(packages: list[Package], fetch: Fetch) -> dict[Package, list[dict[str, Any]]]:
    """The OSV records that affect each package, one per advisory.

    Several databases often publish the same advisory under different ids
    (a GHSA and a PYSEC, say); aliases are merged so each shows once, rated
    with the worst severity any of them gives.
    """
    hits: dict[Package, list[str]] = {}
    for start in range(0, len(packages), _BATCH):
        chunk = packages[start : start + _BATCH]
        body = {
            "queries": [
                {"package": {"name": p.name, "ecosystem": p.ecosystem}, "version": p.version}
                for p in chunk
            ]
        }
        answer = fetch(f"{OSV}/querybatch", body)
        for package, item in zip(chunk, answer.get("results") or [], strict=False):
            ids = [str(v["id"]) for v in (item or {}).get("vulns") or [] if v.get("id")]
            if ids:
                hits[package] = ids
    details: dict[str, dict[str, Any]] = {}
    for vid in sorted({vid for ids in hits.values() for vid in ids}):
        details[vid] = fetch(f"{OSV}/vulns/{vid}", None)
    merged: dict[Package, list[dict[str, Any]]] = {}
    for package, ids in hits.items():
        groups: list[dict[str, Any]] = []
        seen: set[str] = set()
        for vid in ids:
            if vid in seen:
                continue
            vuln = details.get(vid) or {"id": vid}
            same = {vid, *[a for a in vuln.get("aliases") or [] if a in ids]}
            seen |= same
            group = [details.get(a) or {"id": a} for a in sorted(same)]
            # Prefer a GHSA id: it has a severity rating and the most readable page.
            group.sort(key=lambda v: (not str(v.get("id", "")).startswith("GHSA"), v.get("id")))
            best = dict(group[0])
            best["_severity"] = max((_severity(v) for v in group), key=lambda s: s.rank)
            best["_fixed"] = next((f for v in group if (f := _fixed(v, package))), "")
            groups.append(best)
        merged[package] = groups
    return merged


def check_vulnerabilities(
    root: Path,
    files: list[Path],
    *,
    ignore: tuple[str, ...] = (),
    fetch: Fetch | None = None,
) -> list[CheckResult]:
    """Look every locked package up in OSV. Skipped when the project has no lock file."""
    packages, read = locked_packages(root, files)
    if not read:
        return [
            CheckResult(
                NAME,
                Category.SECURITY,
                Status.SKIPPED,
                target=str(root),
                message="No lock file found, so dependencies weren't checked.",
                hint=(
                    "Commit a lock file (uv.lock, poetry.lock, package-lock.json, Cargo.lock "
                    "or pinned requirements.txt) so every build installs the same versions."
                ),
            )
        ]
    try:
        hits = query(packages, fetch or http_fetch)
    except (OSError, ValueError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        return [
            CheckResult(
                NAME,
                Category.SECURITY,
                Status.ERRORED,
                target=str(root),
                message=f"Could not reach the OSV database: {reason}",
                hint=(
                    "This check needs HTTPS access to api.osv.dev. Allow it in your CI network, "
                    'or leave the check out with skip = ["dependency-vulnerabilities"] '
                    "in [tool.prodigyqa.code]."
                ),
            )
        ]
    findings: list[Finding] = []
    for package, vulns in hits.items():
        for vuln in vulns:
            vid = str(vuln.get("id"))
            aliases = {vid, *(vuln.get("aliases") or [])}
            if aliases & set(ignore):
                continue
            fixed = vuln.get("_fixed") or ""
            summary = str(vuln.get("summary") or "").strip().rstrip(".")
            findings.append(
                Finding(
                    vid,
                    f"{package.name} {package.version}: {summary or 'known vulnerability'}.",
                    vuln["_severity"],
                    hint=(
                        f"Upgrade {package.name} to {fixed} or later."
                        if fixed
                        else f"No fixed version yet; consider replacing {package.name}."
                    ),
                    where=package.source,
                    help_url=f"https://osv.dev/vulnerability/{vid}",
                )
            )
    check = result(
        NAME,
        Category.SECURITY,
        findings,
        target=str(root),
        passed=f"None of the {len(packages)} locked package(s) has a known vulnerability.",
        problem="known vulnerabilit(ies)",
        hint="Upgrade each package to the fixed version, then update the lock file.",
        files=len(read),
    )
    check.metrics["packages"] = float(len(packages))
    check.message = (
        f"{len(findings)} known vulnerabilit(ies) in {len(packages)} locked package(s)."
        if findings
        else check.message
    )
    return [check]

"""The one result model shared by tests, NFR checks and (later) evals.

Every kind of check reduces to the same shape::

    Run -> Evidence -> Check -> Score -> Verdict

A :class:`Run` holds many :class:`CheckResult` objects. Each check carries the
evidence it looked at, any :class:`Finding` it made, the metrics it measured and
an optional score. The run's verdict is derived, never stored, so it can't
drift from the checks that produced it.

The model is plain dataclasses and serialises to JSON with a versioned schema,
so reports, CI annotations and coding agents all read the same thing.
"""

from __future__ import annotations

import json
import platform
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Self

SCHEMA_VERSION = "1"

JSONValue = str | int | float | bool | None | list["JSONValue"] | dict[str, "JSONValue"]


class Status(StrEnum):
    """Outcome of one check, ordered from most to least urgent by :data:`URGENCY`."""

    ERRORED = "errored"
    """The check itself could not run (a bug or a broken environment)."""
    FAILED = "failed"
    """The check ran and a gate was not met."""
    WARNED = "warned"
    """The check ran and found something worth fixing, but it does not gate."""
    PASSED = "passed"
    """The check ran and everything was fine."""
    SKIPPED = "skipped"
    """The check did not run, with a reason in ``message``."""


URGENCY: dict[Status, int] = {status: rank for rank, status in enumerate(Status)}
"""Sort key: errored first, skipped last. Reports open on what needs action."""


class Severity(StrEnum):
    """How bad a finding is. Mirrors axe-core's impact levels plus ``info``."""

    INFO = "info"
    MINOR = "minor"
    MODERATE = "moderate"
    SERIOUS = "serious"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        """Return 0 for ``info`` up to 4 for ``critical``."""
        return list(Severity).index(self)


class Category(StrEnum):
    """Which quality attribute a check speaks for."""

    FUNCTIONAL = "functional"
    PERFORMANCE = "performance"
    ACCESSIBILITY = "accessibility"
    SECURITY = "security"
    RELIABILITY = "reliability"
    OBSERVABILITY = "observability"
    VISUAL = "visual"
    AI_COST = "ai-cost"
    CONTENT = "content"


@dataclass(frozen=True, slots=True)
class Evidence:
    """Something a check looked at: a screenshot, a trace, a log, a measurement.

    Small evidence goes in ``data``. Large or binary evidence is written next to
    the report and referenced by a ``path`` relative to the report directory.
    Evidence must never contain secrets: no cookie values, tokens or passwords.
    """

    kind: str
    name: str
    data: JSONValue = None
    path: str | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    """One problem a check found, with a hint the engineer can act on."""

    rule: str
    message: str
    severity: Severity = Severity.MODERATE
    hint: str = ""
    where: str = ""
    help_url: str = ""


@dataclass(slots=True)
class CheckResult:
    """The result of one check against one target.

    Attributes:
        name: Stable identifier such as ``"accessibility"`` or a pytest node id.
        category: The quality attribute this check speaks for.
        status: The outcome. See :class:`Status`.
        target: What was checked, usually a URL or a test node id.
        message: One line that says what happened, in plain words.
        hint: What to do about it, when there is something to do.
        gate: Whether a problem here fails the run. Non-gating problems warn.
        score: Optional score between 0 and 1, for checks that grade.
        metrics: Measured values, with the unit in the key (``"lcp_ms"``).
        findings: Individual problems, most severe first.
        evidence: What the check looked at.
        duration_s: How long the check took.
    """

    name: str
    category: Category
    status: Status
    target: str = ""
    message: str = ""
    hint: str = ""
    gate: bool = True
    score: float | None = None
    metrics: dict[str, float] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    duration_s: float = 0.0

    @property
    def needs_action(self) -> bool:
        """True when an engineer should look at this check."""
        return self.status in {Status.ERRORED, Status.FAILED, Status.WARNED}

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Rebuild a result from :meth:`to_dict` output."""
        return cls(
            name=data["name"],
            category=Category(data["category"]),
            status=Status(data["status"]),
            target=data.get("target", ""),
            message=data.get("message", ""),
            hint=data.get("hint", ""),
            gate=data.get("gate", True),
            score=data.get("score"),
            metrics=dict(data.get("metrics", {})),
            findings=[
                Finding(**{**f, "severity": Severity(f["severity"])})
                for f in data.get("findings", [])
            ],
            evidence=[Evidence(**e) for e in data.get("evidence", [])],
            duration_s=data.get("duration_s", 0.0),
        )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _environment() -> dict[str, str]:
    from prodigyqa import __version__

    return {
        "prodigyqa": __version__,
        "python": platform.python_version(),
        "platform": sys.platform,
    }


@dataclass(slots=True)
class Run:
    """Every check from one invocation, and the verdict they add up to.

    Attributes:
        target: What the run was about, such as a URL or a test path.
        profile: ``"default"`` lets non-gating problems warn. ``"release"``
            turns every warning into a failure.
        checks: The individual results.
    """

    target: str = ""
    profile: str = "default"
    checks: list[CheckResult] = field(default_factory=list)
    started_at: str = field(default_factory=_now)
    finished_at: str = ""
    environment: dict[str, str] = field(default_factory=_environment)
    schema_version: str = SCHEMA_VERSION

    def add(self, *results: CheckResult) -> None:
        """Append results to the run."""
        self.checks.extend(results)

    def finish(self) -> None:
        """Stamp the finish time."""
        self.finished_at = _now()

    @property
    def verdict(self) -> Status:
        """The one answer for the whole run: ``failed``, ``warned`` or ``passed``.

        Errors count as failures, because a check that couldn't run proves
        nothing. Under the ``release`` profile, warnings count as failures too.
        A run with no checks, or only skipped ones, passes vacuously but says so
        in :attr:`summary`.
        """
        statuses = {c.status for c in self.checks}
        if statuses & {Status.FAILED, Status.ERRORED}:
            return Status.FAILED
        if Status.WARNED in statuses:
            return Status.FAILED if self.profile == "release" else Status.WARNED
        return Status.PASSED

    @property
    def exit_code(self) -> int:
        """Process exit code: 0 when the verdict is not ``failed``, 1 otherwise."""
        return 1 if self.verdict is Status.FAILED else 0

    @property
    def summary(self) -> dict[str, int]:
        """Count of checks per status, always with every status present."""
        counts = Counter(c.status for c in self.checks)
        return {status.value: counts.get(status, 0) for status in Status}

    def sorted_checks(self) -> list[CheckResult]:
        """Checks ordered by urgency, then category, then name."""
        return sorted(
            self.checks,
            key=lambda c: (URGENCY[c.status], c.category.value, c.name, c.target),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dict, including the derived verdict and summary."""
        return {
            "schema_version": self.schema_version,
            "target": self.target,
            "profile": self.profile,
            "verdict": self.verdict.value,
            "summary": self.summary,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "environment": self.environment,
            "checks": [c.to_dict() for c in self.sorted_checks()],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialise to JSON."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Rebuild a run from :meth:`to_dict` output.

        Raises:
            ValueError: If the schema version is newer than this library knows.
        """
        version = str(data.get("schema_version", SCHEMA_VERSION))
        if int(version) > int(SCHEMA_VERSION):
            msg = (
                f"results.json uses schema {version}, but this prodigyqa reads up to "
                f"{SCHEMA_VERSION}. Upgrade prodigyqa to read it."
            )
            raise ValueError(msg)
        return cls(
            target=data.get("target", ""),
            profile=data.get("profile", "default"),
            checks=[CheckResult.from_dict(c) for c in data.get("checks", [])],
            started_at=data.get("started_at", ""),
            finished_at=data.get("finished_at", ""),
            environment=dict(data.get("environment", {})),
            schema_version=version,
        )

    @classmethod
    def load(cls, path: str | Path) -> Self:
        """Read a run from a ``results.json`` file."""
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

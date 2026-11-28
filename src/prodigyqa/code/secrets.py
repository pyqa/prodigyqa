"""``secrets``: no live credential is committed to the repository.

A key in the repository is a key anyone with read access has, forever, because
git keeps history. This check reads every text file in the project and looks
for credentials in formats that can't be mistaken for anything else: cloud
keys, tokens from code hosts and chat tools, payment keys, private keys and
passwords written into connection URLs.

The rules are precise on purpose, so a finding is almost always real. Values
that are plainly examples or placeholders (``EXAMPLE``, ``${TOKEN}``,
``<password>``) are left out, and the secret itself is never printed: findings
show its first four characters only.

To accept one line, end it with a comment containing ``prodigyqa:allow`` (the
``gitleaks:allow`` and ``betterleaks:allow`` markers work too). A credential
that was ever committed must be rotated, even after it is removed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from prodigyqa.code._common import result
from prodigyqa.code.files import read_text
from prodigyqa.results import Category, CheckResult, Finding, Severity

NAME = "secrets"
_ALLOW = ("prodigyqa:allow", "gitleaks:allow", "betterleaks:allow")
_PLACEHOLDER = re.compile(
    # Template and format-string slots are where a secret goes, not a secret: ${DB_PASSWORD},
    # {{ .Values.pw }}, <password>, f"{password}", %(password)s and $DB_PASSWORD.
    r"EXAMPLE|\$\{|\{\{|<[^>]*>|^\{\w*\}$|%\(?\w*\)?s|^\$\w+$|"
    r"x{6,}|\*{3,}|changeme|placeholder|dummy|your[_-]",
    re.IGNORECASE,
)
_SKIP_SUFFIXES = frozenset({".lock", ".svg", ".map", ".min.js", ".snap"})
_SKIP_NAMES = frozenset({"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "go.sum"})


@dataclass(frozen=True)
class Rule:
    """One kind of credential and how to recognise it."""

    id: str
    title: str
    pattern: re.Pattern[str]
    severity: Severity = Severity.CRITICAL
    group: int = 0


RULES: tuple[Rule, ...] = (
    Rule(
        "aws-access-key", "AWS access key", re.compile(r"\b((?:AKIA|ASIA)[A-Z0-9]{16})\b"), group=1
    ),
    Rule(
        "github-token",
        "GitHub token",
        re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{60,255})\b"),
        group=1,
    ),
    Rule("gitlab-token", "GitLab token", re.compile(r"\b(glpat-[A-Za-z0-9_-]{20,})\b"), group=1),
    Rule("slack-token", "Slack token", re.compile(r"\b(xox[abposr]-[A-Za-z0-9-]{10,})\b"), group=1),
    Rule(
        "slack-webhook",
        "Slack webhook",
        re.compile(r"(https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{20,})"),
        Severity.SERIOUS,
        group=1,
    ),
    Rule(
        "stripe-live-key",
        "Stripe live key",
        re.compile(r"\b((?:sk|rk)_live_[A-Za-z0-9]{20,})\b"),
        group=1,
    ),
    Rule("google-api-key", "Google API key", re.compile(r"\b(AIza[0-9A-Za-z_-]{35})\b"), group=1),
    Rule(
        "anthropic-api-key",
        "Anthropic API key",
        re.compile(r"\b(sk-ant-[a-z0-9]+-[A-Za-z0-9_-]{40,})"),
        group=1,
    ),
    Rule("npm-token", "npm token", re.compile(r"\b(npm_[A-Za-z0-9]{36})\b"), group=1),
    Rule(
        "pypi-token",
        "PyPI token",
        re.compile(r"\b(pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,})"),
        group=1,
    ),
    Rule(
        "private-key",
        "private key",
        re.compile(
            r"(-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY(?: BLOCK)?-----)"
        ),
        group=1,
    ),
    Rule(
        "password-in-url",
        "password in a URL",
        re.compile(r"\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@'\"]{1,64}:([^\s:/@'\"]{4,128})@[\w.-]+"),
        Severity.SERIOUS,
        group=1,
    ),
)


def _redact(secret: str) -> str:
    return f"{secret[:4]}..." if len(secret) > 8 else "..."


def scan(name: str, text: str) -> list[Finding]:
    """Every credential in one file's text, with the value redacted."""
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), 1):
        if any(marker in line for marker in _ALLOW):
            continue
        for rule in RULES:
            for match in rule.pattern.finditer(line):
                secret = match[rule.group]
                if _PLACEHOLDER.search(secret) or (
                    rule.id == "password-in-url" and secret.lower() in ("pass", "password")
                ):
                    continue
                found.append(
                    Finding(
                        rule.id,
                        f"A {rule.title} ({_redact(secret)}) is in the repository.",
                        rule.severity,
                        hint=(
                            "Rotate it now, then read it from an environment variable or a "
                            "secret store. Removing it from the file doesn't remove it from "
                            "git history."
                        ),
                        where=f"{name}:{number}",
                    )
                )
    return found


def check_secrets(
    root: Path, files: list[Path], *, ignore: tuple[str, ...] = ()
) -> list[CheckResult]:
    """Look for committed credentials in every text file of the project."""
    findings: list[Finding] = []
    checked = 0
    for path in files:
        if path.name in _SKIP_NAMES or "".join(path.suffixes[-2:]).lower() in _SKIP_SUFFIXES:
            continue
        if path.suffix.lower() in _SKIP_SUFFIXES:
            continue
        text = read_text(root / path)
        if text is None:
            continue
        checked += 1
        findings += scan(path.as_posix(), text)
    findings = [f for f in findings if f.rule not in ignore]
    return [
        result(
            NAME,
            Category.SECURITY,
            findings,
            target=str(root),
            passed=f"No credentials found in {checked} file(s).",
            problem="credential(s)",
            hint="Rotate each credential first; deleting the line doesn't make it safe.",
            files=checked,
        )
    ]

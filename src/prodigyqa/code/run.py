"""Run every code check on one project folder."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

from prodigyqa.code.config_files import check_config_files
from prodigyqa.code.deploy import check_deploy_files
from prodigyqa.code.environments import check_environments
from prodigyqa.code.files import changed_files, project_files
from prodigyqa.code.migrations import check_migrations
from prodigyqa.code.secrets import check_secrets
from prodigyqa.code.vulnerabilities import Fetch, check_vulnerabilities
from prodigyqa.config import CodeConfig
from prodigyqa.results import Category, CheckResult, Status

CHECKS = (
    "config-files",
    "deploy-files",
    "migration-safety",
    "environment-isolation",
    "secrets",
    "dependency-vulnerabilities",
)
"""Every code check, in the order the report lists them."""


def check_code(
    root: Path,
    settings: CodeConfig | None = None,
    *,
    env: dict[str, str] | None = None,
    fetch: Fetch | None = None,
) -> list[CheckResult]:
    """Run the code checks on ``root`` and return their results.

    Args:
        root: The project folder. In a git checkout, only tracked and new,
            unignored files are read, so build output and ``.venv`` stay out.
        settings: ``[tool.prodigyqa.code]``. The defaults need no config.
        env: The environment, for finding a pull request's base branch.
        fetch: How to call the OSV database. Tests pass a fake; None uses HTTPS.
    """
    settings = settings or CodeConfig()
    root = root.resolve()
    if not root.is_dir():
        return [
            CheckResult(
                "code",
                Category.RELIABILITY,
                Status.ERRORED,
                target=str(root),
                message=f"{root} is not a folder.",
                hint="Pass the project folder, like: prodigyqa check --code .",
            )
        ]
    files = project_files(root, settings.exclude)
    ignore = settings.ignore
    steps: dict[str, Callable[[], list[CheckResult]]] = {
        "config-files": lambda: check_config_files(root, files, ignore=ignore),
        "deploy-files": lambda: check_deploy_files(root, files, ignore=ignore),
        "migration-safety": lambda: check_migrations(
            root,
            files,
            changed_files(root, dict(os.environ) if env is None else env),
            allow=settings.allow_destructive,
            ignore=ignore,
        ),
        "environment-isolation": lambda: check_environments(
            root,
            files,
            markers=settings.live_markers,
            ignore_hosts=settings.ignore_hosts,
            ignore=ignore,
        ),
        "secrets": lambda: check_secrets(root, files, ignore=ignore),
        "dependency-vulnerabilities": lambda: check_vulnerabilities(
            root, files, ignore=ignore, fetch=fetch
        ),
    }
    results: list[CheckResult] = []
    for name in CHECKS:
        if name in settings.skip:
            continue
        started = time.perf_counter()
        try:
            found = steps[name]()
        except Exception as exc:  # noqa: BLE001 - one broken check mustn't hide the others
            found = [
                CheckResult(
                    name,
                    Category.RELIABILITY,
                    Status.ERRORED,
                    target=str(root),
                    message=f"The check stopped: {type(exc).__name__}: {exc}.",
                    hint="Please report it with the file that caused it.",
                )
            ]
        for check in found:
            check.duration_s = round(time.perf_counter() - started, 3)
        results.extend(found)
    return results

"""Which files the code checks read, and which of them this branch changed.

In a git repository the list comes from git itself (tracked files plus new
ones that aren't ignored), so ``.gitignore`` is respected without prodigyqa
knowing its rules. Outside git, the folder is walked and the usual build and
dependency folders are left out.
"""

from __future__ import annotations

import fnmatch
import os
import subprocess
from pathlib import Path

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".tox",
        ".nox",
        "dist",
        "build",
        "site",
        "target",
        ".terraform",
        "vendor",
        "prodigyqa-report",
    }
)
MAX_BYTES = 2_000_000
"""Files bigger than this are generated or data, not something people edit."""


def _git(root: Path, *args: str) -> list[str] | None:
    try:
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            ["git", "-C", str(root), *args],  # noqa: S607 - git from PATH, like any CI tool
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    return [line for line in done.stdout.splitlines() if line]


def _walk(root: Path) -> list[str]:
    found: list[str] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        base = Path(folder).relative_to(root)
        found.extend((base / name).as_posix() for name in sorted(names))
    return found


def project_files(root: Path, exclude: tuple[str, ...] = ()) -> list[Path]:
    """Every file worth checking under ``root``, as paths relative to it.

    Args:
        root: The project folder.
        exclude: Glob patterns, relative to ``root``, to leave out, such as
            ``"tests/fixtures/*"``.
    """
    names = _git(root, "ls-files", "--cached", "--others", "--exclude-standard")
    if names is None:
        names = _walk(root)
    picked: list[Path] = []
    for name in sorted(set(names)):
        parts = name.split("/")
        if any(part in SKIP_DIRS for part in parts[:-1]):
            continue
        if any(fnmatch.fnmatch(name, pattern) for pattern in exclude):
            continue
        path = root / name
        try:
            if not path.is_file() or path.stat().st_size > MAX_BYTES:
                continue
        except OSError:
            continue
        picked.append(Path(name))
    return picked


def base_ref(root: Path, env: dict[str, str] | None = None) -> str | None:
    """The commit this branch started from, or None when it can't be told.

    On a GitHub pull request that is the merge base with the target branch;
    elsewhere, the merge base with the remote's default branch.
    """
    environ = os.environ if env is None else env
    candidates = []
    if environ.get("GITHUB_BASE_REF"):
        candidates.append(f"origin/{environ['GITHUB_BASE_REF']}")
    candidates += ["origin/HEAD", "origin/main", "origin/master"]
    for candidate in candidates:
        found = _git(root, "merge-base", "HEAD", candidate)
        if found:
            return found[0]
    return None


def changed_files(root: Path, env: dict[str, str] | None = None) -> set[str] | None:
    """Files this branch added or changed, including uncommitted ones.

    Returns:
        Paths relative to ``root``, or None when there is no base to compare with.
    """
    base = base_ref(root, env)
    if base is None:
        return None
    changed = _git(root, "diff", "--name-only", "--diff-filter=ACMR", base)
    new = _git(root, "ls-files", "--others", "--exclude-standard")
    if changed is None:
        return None
    # git prints paths relative to the repository top, which may be above root.
    top = _git(root, "rev-parse", "--show-prefix") or [""]
    prefix = top[0]
    names = {name.removeprefix(prefix) for name in changed if name.startswith(prefix)}
    return names | set(new or [])


def read_text(path: Path) -> str | None:
    """The file as text, or None when it is binary or can't be read."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")

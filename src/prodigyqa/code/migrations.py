"""``migration-safety``: no new database migration drops data without saying so.

A migration that drops a table or a column can't be undone once it has run in
production, and it is easy to miss in review. This check reads the migration
files this branch adds or changes and flags every statement that destroys
data: SQL ``DROP TABLE``, ``DROP COLUMN``, ``TRUNCATE`` and the like, and the
same operations in Alembic, Django, Rails, Flyway and Liquibase.

Only new and changed migrations are read, so old ones that already ran never
fail a build. Steps that only undo a migration (Alembic's ``downgrade``,
Rails' ``down``) are left out. When a drop is intended, list the file in
``allow_destructive`` under ``[tool.prodigyqa.code]``, so the decision is
written down and reviewed with the change.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from prodigyqa.code._common import result
from prodigyqa.code.files import read_text
from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

NAME = "migration-safety"
_DIRS = re.compile(
    r"(^|/)(migrations?|alembic/versions|db/migrate|flyway|liquibase|db/changelogs?)/",
    re.IGNORECASE,
)
_SQL = re.compile(
    r"\b(DROP\s+(?:TABLE|COLUMN|SCHEMA|DATABASE|VIEW)|TRUNCATE(?:\s+TABLE)?|"
    r"ALTER\s+TABLE\s+\S+\s+DROP(?!\s+(?:CONSTRAINT|DEFAULT|NOT\s+NULL|INDEX)))\b",
    re.IGNORECASE,
)
_CALLS = re.compile(
    r"\b(op\.drop_table|op\.drop_column|migrations\.DeleteModel|migrations\.RemoveField|"
    r"drop_table|remove_column|remove_columns|dropTable|dropColumn)\b"
)
_UNDO = re.compile(r"^(\s*)def\s+(downgrade|down)\b")
_SUFFIXES = (".sql", ".py", ".rb", ".xml", ".yaml", ".yml", ".json")


def is_migration(path: Path) -> bool:
    """Whether a file looks like a database migration by where it lives."""
    name = path.as_posix()
    return path.suffix.lower() in _SUFFIXES and bool(_DIRS.search(name))


def _without_undo(text: str) -> list[tuple[int, str]]:
    """The lines that run on the way up, with SQL ``--`` comments removed."""
    kept: list[tuple[int, str]] = []
    skipping: int | None = None
    for number, line in enumerate(text.splitlines(), 1):
        if skipping is not None:
            indent = len(line) - len(line.lstrip())
            if line.strip() and indent <= skipping and not line.lstrip().startswith("#"):
                skipping = None
            else:
                continue
        match = _UNDO.match(line)
        if match:
            skipping = len(match[1])
            continue
        kept.append((number, line.split("--", 1)[0]))
    return kept


def destructive(name: str, text: str) -> list[Finding]:
    """Every statement in one migration that destroys data."""
    return [
        Finding(
            "destructive-migration",
            f"{' '.join(match[0].split())} destroys data and can't be undone once it runs.",
            Severity.SERIOUS,
            hint=(
                "Expand then contract: stop using it in one release, drop it in a later "
                "one. If the drop is intended now, add the file to allow_destructive."
            ),
            where=f"{name}:{number}",
        )
        for number, line in _without_undo(text)
        for match in [*_SQL.finditer(line), *_CALLS.finditer(line)]
    ]


def check_migrations(
    root: Path,
    files: list[Path],
    changed: set[str] | None,
    *,
    allow: tuple[str, ...] = (),
    ignore: tuple[str, ...] = (),
) -> list[CheckResult]:
    """Check new and changed migrations. Skipped when the project has none.

    Args:
        root: The project folder.
        files: Every project file.
        changed: The files this branch changed, or None when that can't be told,
            in which case every migration is read and problems only warn.
        allow: Glob patterns of migrations whose drops are intended.
        ignore: Rule ids to leave out.
    """
    migrations = [path for path in files if is_migration(path)]
    if not migrations:
        return []
    picked = [
        path
        for path in migrations
        if (changed is None or path.as_posix() in changed)
        and not any(fnmatch.fnmatch(path.as_posix(), pattern) for pattern in allow)
    ]
    findings: list[Finding] = []
    for path in picked:
        text = read_text(root / path)
        if text is not None:
            findings += destructive(path.as_posix(), text)
    findings = [f for f in findings if f.rule not in ignore]
    check = result(
        NAME,
        Category.RELIABILITY,
        findings,
        target=str(root),
        passed=(
            f"None of the {len(picked)} new or changed migration(s) drops data."
            if changed is not None
            else f"None of the {len(picked)} migration(s) drops data."
        ),
        problem="destructive step(s)",
        hint="Each finding names the file and line of a statement that destroys data.",
        files=len(picked),
        gate=changed is not None,
    )
    if changed is None:
        check.message += " Every migration was read, because this isn't a branch with a base."
        if check.status is Status.WARNED:
            check.hint += " Run it on a pull request to check only the new migrations."
    return [check]

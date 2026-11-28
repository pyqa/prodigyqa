"""``config-files``: every JSON, YAML and TOML file parses, with no surprises.

Most outages in a typical incident review start in a config file, not in code:
a missing quote, a key written twice, a value YAML reads differently from how
it looks. This check reads every config file in the project and reports:

``syntax`` (critical)
    The file doesn't parse, so whatever reads it fails at start-up.
``duplicate-key`` (serious)
    A key appears twice in one mapping. Parsers keep one and drop the other
    without a word, so a setting silently isn't what the file says.
``ambiguous-value`` (moderate, YAML only)
    An unquoted value YAML 1.1 turns into something else: ``no`` and ``on``
    become booleans, ``0755`` an octal number, ``1:30`` the number 90. Quote it.

JSON files with comments (``tsconfig.json``, editor settings) are accepted.
Helm chart templates are skipped, because they are templates, not YAML.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

from prodigyqa.code._common import result
from prodigyqa.code.files import read_text
from prodigyqa.results import Category, CheckResult, Finding, Severity, Status

NAME = "config-files"
HELP = "https://yaml.org/type/bool.html"
_YAML = (".yaml", ".yml")
_INT_SURPRISE = re.compile(r"^[-+]?(0[0-9_]+|[0-9][0-9_]*(:[0-5]?[0-9])+)$")
_TOML_LINE = re.compile(r"line (\d+)")


def _finding(rule: str, message: str, severity: Severity, where: str, hint: str) -> Finding:
    return Finding(rule, message, severity, hint=hint, where=where)


def _strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas, leaving strings alone."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            out.append(c)
            i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _json(name: str, text: str) -> list[Finding]:
    duplicates: list[str] = []

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        seen: set[str] = set()
        for key, _ in items:
            if key in seen:
                duplicates.append(key)
            seen.add(key)
        return dict(items)

    try:
        json.loads(text, object_pairs_hook=pairs)
    except json.JSONDecodeError as first:
        duplicates.clear()
        try:
            json.loads(_strip_jsonc(text), object_pairs_hook=pairs)
        except json.JSONDecodeError:
            return [
                _finding(
                    "syntax",
                    f"Not valid JSON: {first.msg}.",
                    Severity.CRITICAL,
                    f"{name}:{first.lineno}",
                    "Look for a missing quote, comma or bracket on or just before this line.",
                )
            ]
    return [
        _finding(
            "duplicate-key",
            f'The key "{key}" is written twice; only the last one is used.',
            Severity.SERIOUS,
            _second(name, text, key),
            "Keep one of them.",
        )
        for key in dict.fromkeys(duplicates)
    ]


def _second(name: str, text: str, key: str) -> str:
    """Where a duplicated JSON key is written the second time, as file:line."""
    spots = [m.start() for m in re.finditer(re.escape(json.dumps(key)) + r"\s*:", text)]
    if len(spots) < 2:  # pragma: no cover - the key was escaped differently
        return name
    return f"{name}:{text.count(chr(10), 0, spots[1]) + 1}"


def _toml(name: str, text: str) -> list[Finding]:
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        line = m[1] if (m := _TOML_LINE.search(str(exc))) else ""
        return [
            _finding(
                "syntax",
                f"Not valid TOML: {exc}.",
                Severity.CRITICAL,
                f"{name}:{line}" if line else name,
                "TOML strings need quotes, and a key or table can be defined only once.",
            )
        ]
    return []


def _yaml_nodes(node: Any, name: str, found: list[Finding]) -> None:
    import yaml

    if isinstance(node, yaml.MappingNode):
        seen: set[str] = set()
        for key, value in node.value:
            if isinstance(key, yaml.ScalarNode) and key.value != "<<":
                if key.value in seen:
                    found.append(
                        _finding(
                            "duplicate-key",
                            f'The key "{key.value}" is written twice in one mapping; '
                            "only the last one is used.",
                            Severity.SERIOUS,
                            f"{name}:{key.start_mark.line + 1}",
                            "Keep one of them.",
                        )
                    )
                seen.add(key.value)
            _yaml_nodes(value, name, found)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _yaml_nodes(item, name, found)
    elif isinstance(node, yaml.ScalarNode) and node.style is None:
        value, tag = node.value, node.tag
        surprise = ""
        if tag.endswith(":bool") and value.lower() not in ("true", "false"):
            surprise = f"a boolean ({value.lower() in ('yes', 'y', 'on')})"
        elif tag.endswith(":int") and _INT_SURPRISE.match(value):
            surprise = "a number that isn't what it looks like"
        if surprise:
            found.append(
                _finding(
                    "ambiguous-value",
                    f"{value} is read as {surprise}, not the text {value!r}.",
                    Severity.MODERATE,
                    f"{name}:{node.start_mark.line + 1}",
                    f'Quote it, like "{value}", or write true or false if you meant a boolean.',
                )
            )


def _yaml(name: str, text: str) -> list[Finding]:
    import yaml

    try:
        documents = list(yaml.compose_all(text, Loader=yaml.SafeLoader))
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = f":{mark.line + 1}" if mark else ""
        return [
            _finding(
                "syntax",
                f"Not valid YAML: {exc.problem or exc.context}.",
                Severity.CRITICAL,
                f"{name}{line}",
                "Check the indentation and quoting on this line and the one before.",
            )
        ]
    except yaml.YAMLError as exc:
        return [_finding("syntax", f"Not valid YAML: {exc}.", Severity.CRITICAL, name, "")]
    found: list[Finding] = []
    for document in documents:
        _yaml_nodes(document, name, found)
    return found


def _is_chart_template(path: Path, root: Path) -> bool:
    parts = path.parts
    if "templates" not in parts:
        return False
    chart = root.joinpath(*parts[: parts.index("templates")])
    return (chart / "Chart.yaml").is_file()


def check_config_files(
    root: Path, files: list[Path], *, ignore: tuple[str, ...] = ()
) -> list[CheckResult]:
    """Parse every config file and report syntax errors, duplicate keys and YAML surprises."""
    try:
        import yaml  # noqa: F401
    except ImportError:
        has_yaml = False
    else:
        has_yaml = True
    findings: list[Finding] = []
    checked = 0
    skipped_yaml = 0
    for path in files:
        suffix = path.suffix.lower()
        if suffix not in (".json", ".toml", *_YAML):
            continue
        if suffix in _YAML and not has_yaml:
            skipped_yaml += 1
            continue
        if suffix in _YAML and _is_chart_template(path, root):
            continue
        text = read_text(root / path)
        if text is None:
            continue
        checked += 1
        name = path.as_posix()
        if suffix == ".json":
            findings += _json(name, text)
        elif suffix == ".toml":
            findings += _toml(name, text)
        else:
            findings += _yaml(name, text)
    findings = [f for f in findings if f.rule not in ignore]
    check = result(
        NAME,
        Category.RELIABILITY,
        findings,
        target=str(root),
        passed=f"All {checked} config file(s) parse, with no duplicate keys.",
        problem="config problem(s)",
        hint="Each finding names the file and line. Fix the syntax errors first.",
        files=checked,
    )
    if skipped_yaml:
        check.message += f" {skipped_yaml} YAML file(s) were not read."
        if check.status is Status.PASSED:
            check.status = Status.WARNED
        check.hint = (check.hint + " " if check.hint else "") + (
            "Install the code extra to check YAML: pip install 'prodigyqa[code]'"
        )
    check.findings = [
        replace(f, help_url=HELP) if f.rule == "ambiguous-value" else f for f in check.findings
    ]
    return [check]

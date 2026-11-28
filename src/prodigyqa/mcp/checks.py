"""The five MCP gates: pure functions from a :class:`ServerSnapshot` to check results.

=====================  ==============  ====================================================
Check                  Category        What it gates
=====================  ==============  ====================================================
``mcp-contract``       reliability     Breaking changes against the approved contract
``mcp-conformance``    functional      What the MCP spec says a server MUST do
``mcp-scenarios``      functional      Your scenarios return what you said they would
``mcp-latency``        performance     p95 per tool and listing time, against budgets
``mcp-tool-poisoning`` security        Hidden instructions in what the model will read
=====================  ==============  ====================================================

Like the page checks, a hard problem **fails**, something worth fixing
**warns**, and what could not be checked is **skipped** with the reason.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prodigyqa.mcp.probe import BAD_ARGUMENTS_LABEL, UNKNOWN_TOOL_LABEL
from prodigyqa.mcp.scenarios import Scenario, evaluate
from prodigyqa.mcp.snapshot import (
    ServerSnapshot,
    ToolCall,
    contract_path,
    read_contract,
    write_contract,
)
from prodigyqa.nfr.checks import Thresholds
from prodigyqa.results import Category, CheckResult, Evidence, Finding, Severity, Status

_SPEC_TOOLS_URL = "https://modelcontextprotocol.io/specification/draft/server/tools"
_POISONING_URL = "https://invariantlabs.ai/blog/introducing-mcp-scan"


def _result(
    name: str,
    category: Category,
    snapshot: ServerSnapshot,
    findings: list[Finding],
    *,
    ok_message: str,
    hint: str = "",
    metrics: dict[str, float] | None = None,
    evidence: list[Evidence] | None = None,
) -> CheckResult:
    findings = sorted(findings, key=lambda f: -f.severity.rank)
    worst = max((f.severity.rank for f in findings), default=-1)
    if worst >= Severity.SERIOUS.rank:
        status = Status.FAILED
    elif worst > Severity.INFO.rank:
        status = Status.WARNED
    else:
        status = Status.PASSED
    problems = [f for f in findings if f.severity is not Severity.INFO]
    return CheckResult(
        name=name,
        category=category,
        status=status,
        target=snapshot.label,
        message=f"{len(problems)} problem(s)" if problems else ok_message,
        hint=hint if status is not Status.PASSED else "",
        metrics=metrics or {},
        findings=findings,
        evidence=evidence or [],
    )


# -- 1. contract ------------------------------------------------------------------

BREAKING, SAFETY, DESCRIPTION, ADDITIVE = "breaking", "safety", "description", "additive"
_CHANGE_SEVERITY = {
    BREAKING: Severity.SERIOUS,
    SAFETY: Severity.SERIOUS,
    DESCRIPTION: Severity.MODERATE,
    ADDITIVE: Severity.MINOR,
}


@dataclass(frozen=True, slots=True)
class Change:
    """One difference between the approved contract and the server today."""

    kind: str
    """``breaking``, ``safety``, ``description`` or ``additive``."""
    where: str
    message: str


def _types(schema: Any) -> set[str]:
    if not isinstance(schema, dict):
        return set()
    value = schema.get("type")
    if isinstance(value, str):
        return {value}
    if isinstance(value, list):
        return {v for v in value if isinstance(v, str)}
    return set()


def _props(schema: Any) -> dict[str, Any]:
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return {}
    return dict(schema["properties"])


def _required(schema: Any) -> set[str]:
    if not isinstance(schema, dict) or not isinstance(schema.get("required"), list):
        return set()
    return {r for r in schema["required"] if isinstance(r, str)}


def _diff_input(old: Any, new: Any, where: str) -> Iterator[Change]:
    """What a client sending arguments to this schema would trip over."""
    old_props, new_props = _props(old), _props(new)
    for name in sorted(old_props.keys() - new_props.keys()):
        yield Change(BREAKING, f"{where}.{name}", "argument was removed")
    for name in sorted(_required(new) - _required(old)):
        yield Change(BREAKING, f"{where}.{name}", "argument is now required")
    for name in sorted(new_props.keys() - old_props.keys()):
        if name not in _required(new):
            yield Change(ADDITIVE, f"{where}.{name}", "new optional argument")
    for name in sorted(old_props.keys() & new_props.keys()):
        yield from _diff_property(old_props[name], new_props[name], f"{where}.{name}", narrow=True)


def _diff_output(old: Any, new: Any, where: str) -> Iterator[Change]:
    """What a client reading results shaped by this schema would trip over."""
    if old is None and new is None:
        return
    if new is None:
        yield Change(BREAKING, where, "output schema was removed")
        return
    if old is None:
        yield Change(ADDITIVE, where, "output schema was added")
        return
    old_props, new_props = _props(old), _props(new)
    for name in sorted(old_props.keys() - new_props.keys()):
        yield Change(BREAKING, f"{where}.{name}", "output field was removed")
    for name in sorted(_required(old) - _required(new)):
        if name in new_props:
            yield Change(BREAKING, f"{where}.{name}", "output field is no longer guaranteed")
    for name in sorted(new_props.keys() - old_props.keys()):
        yield Change(ADDITIVE, f"{where}.{name}", "new output field")
    for name in sorted(old_props.keys() & new_props.keys()):
        yield from _diff_property(old_props[name], new_props[name], f"{where}.{name}", narrow=False)


def _diff_property(old: Any, new: Any, where: str, *, narrow: bool) -> Iterator[Change]:
    old_types, new_types = _types(old), _types(new)
    if old_types and new_types and old_types != new_types:
        # For inputs, accepting more types is safe; for outputs, returning more is not.
        widened = old_types <= new_types if narrow else new_types <= old_types
        kind = ADDITIVE if widened else BREAKING
        yield Change(kind, where, f"type changed from {sorted(old_types)} to {sorted(new_types)}")
    if isinstance(old, dict) and isinstance(new, dict):
        old_enum, new_enum = old.get("enum"), new.get("enum")
        if isinstance(old_enum, list) and isinstance(new_enum, list):
            dropped = [v for v in old_enum if v not in new_enum]
            if dropped and narrow:
                yield Change(BREAKING, where, f"no longer accepts {dropped!r}")
        if old.get("description", "") != new.get("description", ""):
            yield Change(DESCRIPTION, where, "description changed")
        if _props(old) or _props(new):
            nested = _diff_input if narrow else _diff_output
            yield from nested(old, new, where)


def _diff_annotations(old: dict[str, Any], new: dict[str, Any], where: str) -> Iterator[Change]:
    if old.get("read_only_hint") is True and new.get("read_only_hint") is not True:
        yield Change(SAFETY, where, "is no longer marked read-only")
    if old.get("destructive_hint") is not True and new.get("destructive_hint") is True:
        yield Change(SAFETY, where, "is now marked destructive")


def diff_contracts(old: dict[str, Any], new: dict[str, Any]) -> list[Change]:
    """Every difference between two contracts, classified by what it does to clients."""
    old_tools, new_tools = old.get("tools", {}), new.get("tools", {})
    changes = [
        Change(BREAKING, f"tool {name}", "tool was removed")
        for name in sorted(old_tools.keys() - new_tools.keys())
    ]
    changes.extend(
        Change(ADDITIVE, f"tool {name}", "new tool")
        for name in sorted(new_tools.keys() - old_tools.keys())
    )
    for name in sorted(old_tools.keys() & new_tools.keys()):
        before, after = old_tools[name], new_tools[name]
        where = f"tool {name}"
        if before.get("description", "") != after.get("description", ""):
            changes.append(Change(DESCRIPTION, where, "description changed"))
        changes.extend(_diff_input(before.get("input_schema"), after.get("input_schema"), where))
        changes.extend(
            _diff_output(before.get("output_schema"), after.get("output_schema"), f"{where} output")
        )
        changes.extend(
            _diff_annotations(before.get("annotations", {}), after.get("annotations", {}), where)
        )
    for section, label in (("resources", "resource"), ("prompts", "prompt")):
        before_all, after_all = old.get(section, {}), new.get(section, {})
        changes.extend(
            Change(BREAKING, f"{label} {key}", f"{label} was removed")
            for key in sorted(before_all.keys() - after_all.keys())
        )
        changes.extend(
            Change(ADDITIVE, f"{label} {key}", f"new {label}")
            for key in sorted(after_all.keys() - before_all.keys())
        )
        for key in sorted(before_all.keys() & after_all.keys()):
            before, after = before_all[key], after_all[key]
            if before.get("description", "") != after.get("description", ""):
                changes.append(Change(DESCRIPTION, f"{label} {key}", "description changed"))
            if section == "prompts":
                old_args, new_args = before.get("arguments", {}), after.get("arguments", {})
                for arg in sorted(new_args):
                    newly_required = new_args[arg].get("required") and not old_args.get(
                        arg, {}
                    ).get("required")
                    if newly_required:
                        changes.append(
                            Change(BREAKING, f"prompt {key}.{arg}", "argument is now required")
                        )
    return changes


def _shown(path: Path) -> str:
    """A path as the engineer typed it: relative to where they are, when it can be."""
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def check_contract(
    snapshot: ServerSnapshot, contracts_dir: str | Path, *, update: bool = False
) -> CheckResult:
    """Compare the server with its approved contract, recording one the first time."""
    path = contract_path(contracts_dir, snapshot)
    current = snapshot.contract()
    approved = read_contract(path)
    shown = _shown(path)
    evidence = [Evidence("contract", "approved contract", data=shown)]
    if approved is None or update:
        write_contract(path, current)
        if approved is None:
            return CheckResult(
                "mcp-contract",
                Category.RELIABILITY,
                Status.WARNED,
                target=snapshot.label,
                message=f"No approved contract yet, so this one was recorded at {shown}.",
                hint="Review the file and commit it. From then on, breaking changes fail.",
                evidence=evidence,
            )
    changes = diff_contracts(approved, current)
    if update:
        return CheckResult(
            "mcp-contract",
            Category.RELIABILITY,
            Status.PASSED,
            target=snapshot.label,
            message=f"Approved {len(changes)} change(s) and updated {shown}.",
            evidence=evidence,
        )
    findings = [
        Finding(
            rule=f"contract-{c.kind}",
            message=f"{c.where}: {c.message}",
            severity=_CHANGE_SEVERITY[c.kind],
            where=c.where,
            hint=_CHANGE_HINTS[c.kind],
        )
        for c in changes
    ]
    return _result(
        "mcp-contract",
        Category.RELIABILITY,
        snapshot,
        findings,
        ok_message="Matches the approved contract.",
        hint="If the changes are intended, approve them with --update-contract and commit "
        "the file.",
        evidence=evidence,
    )


_CHANGE_HINTS = {
    BREAKING: "Clients built against the approved contract will break. Keep the old shape, "
    "or ship it as a new tool and deprecate the old one.",
    SAFETY: "A tool became riskier for clients that auto-approve read-only tools.",
    DESCRIPTION: "The model reads descriptions. A changed description after approval is how a "
    "rug pull works, so review the new text.",
    ADDITIVE: "Safe for clients. Approve it with --update-contract so the baseline stays current.",
}


# -- 2. conformance ------------------------------------------------------------------


def _schema_problem(schema: Any, *, root_object: bool) -> str:
    from jsonschema.exceptions import SchemaError
    from jsonschema.validators import Draft202012Validator, validator_for

    if not isinstance(schema, dict):
        return "is not a JSON Schema object"
    if root_object and schema.get("type") != "object":
        return 'must have "type": "object" at the root'
    try:
        validator_for(schema, default=Draft202012Validator).check_schema(schema)
    except SchemaError as exc:
        return f"is not valid JSON Schema: {exc.message}"
    return ""


def _structured_problem(schema: Any, value: Any) -> str:
    from jsonschema.exceptions import ValidationError
    from jsonschema.validators import Draft202012Validator, validator_for

    try:
        validator_for(schema, default=Draft202012Validator)(schema).validate(value)
    except ValidationError as exc:
        return str(exc.message)
    return ""


def _name_findings(snapshot: ServerSnapshot) -> Iterator[Finding]:
    from mcp.shared.tool_name_validation import validate_tool_name

    seen: set[str] = set()
    for tool in snapshot.tools:
        result = validate_tool_name(tool.name)
        if not result.is_valid:
            yield Finding(
                "tool-name",
                f"Tool name {tool.name!r} breaks the MCP naming rules.",
                Severity.MODERATE,
                hint="Use 1 to 128 of A-Z, a-z, 0-9, _, - and . only.",
                where=f"tool {tool.name}",
                help_url=_SPEC_TOOLS_URL,
            )
        elif result.warnings:
            yield Finding(
                "tool-name",
                f"Tool name {tool.name!r}: {'; '.join(result.warnings)}",
                Severity.MINOR,
                where=f"tool {tool.name}",
                help_url=_SPEC_TOOLS_URL,
            )
        if tool.name in seen:
            yield Finding(
                "duplicate-tool",
                f"Two tools are called {tool.name!r}; clients can only call one of them.",
                Severity.SERIOUS,
                where=f"tool {tool.name}",
            )
        seen.add(tool.name)


def _schema_findings(snapshot: ServerSnapshot) -> Iterator[Finding]:
    for tool in snapshot.tools:
        where = f"tool {tool.name}"
        if problem := _schema_problem(tool.input_schema, root_object=True):
            yield Finding(
                "input-schema",
                f"{tool.name}: inputSchema {problem}.",
                Severity.SERIOUS,
                hint="A tool with no arguments uses "
                '{"type": "object", "additionalProperties": false}.',
                where=where,
                help_url=_SPEC_TOOLS_URL,
            )
        if tool.output_schema is not None and (
            problem := _schema_problem(tool.output_schema, root_object=False)
        ):
            yield Finding(
                "output-schema",
                f"{tool.name}: outputSchema {problem}.",
                Severity.SERIOUS,
                where=where,
                help_url=_SPEC_TOOLS_URL,
            )
        if not tool.description.strip():
            yield Finding(
                "tool-description",
                f"{tool.name} has no description.",
                Severity.MINOR,
                hint="Models pick tools by their description. Say what it does and when to use it.",
                where=where,
            )


def _call_findings(snapshot: ServerSnapshot) -> Iterator[Finding]:
    for call in snapshot.calls:
        if call.label == UNKNOWN_TOOL_LABEL and call.ok:
            yield Finding(
                "unknown-tool",
                f"Calling a tool that does not exist ({call.tool}) succeeded.",
                Severity.SERIOUS,
                hint="Return a protocol error (-32602) or an isError result for unknown tools.",
                help_url=_SPEC_TOOLS_URL,
            )
        elif call.label == BAD_ARGUMENTS_LABEL and call.ok:
            yield Finding(
                "argument-validation",
                f"{call.tool} accepted a call with its required arguments missing.",
                Severity.MODERATE,
                hint="Validate arguments against inputSchema and return an error the model "
                "can read.",
                where=f"tool {call.tool}",
            )
        elif call.ok and (tool := snapshot.tool(call.tool)) and tool.output_schema is not None:
            if call.structured is None:
                yield Finding(
                    "structured-output",
                    f"{call.tool} declares an outputSchema but returned no structuredContent.",
                    Severity.SERIOUS,
                    where=f"tool {call.tool}",
                    help_url=_SPEC_TOOLS_URL,
                )
            elif problem := _structured_problem(tool.output_schema, call.structured):
                yield Finding(
                    "structured-output",
                    f"{call.tool} returned structuredContent that breaks its outputSchema: "
                    f"{problem}",
                    Severity.SERIOUS,
                    where=f"tool {call.tool}",
                    help_url=_SPEC_TOOLS_URL,
                )


def _server_findings(snapshot: ServerSnapshot) -> Iterator[Finding]:
    if not snapshot.name:
        yield Finding("server-info", "initialize returned no serverInfo.name.", Severity.MINOR)
    for method, error in snapshot.listing_errors.items():
        yield Finding(
            "listing",
            f"{method} failed although the server declared the capability: {error}",
            Severity.SERIOUS,
            where=method,
        )
    for method in snapshot.pagination_loops:
        yield Finding(
            "pagination",
            f"{method} kept returning a nextCursor it had already sent, or never stopped.",
            Severity.SERIOUS,
            hint="Omit nextCursor on the last page.",
            where=method,
        )
    for access in snapshot.accesses:
        if not access.ok:
            verb = "read" if access.kind == "resource" else "get"
            yield Finding(
                f"{access.kind}-{verb}",
                f"Listed {access.kind} {access.name} could not be {verb}: {access.error[:200]}",
                Severity.MODERATE,
                where=f"{access.kind} {access.name}",
            )


def check_conformance(snapshot: ServerSnapshot, limits: Thresholds | None = None) -> CheckResult:
    """What the spec says a server MUST do fails; what it SHOULD do warns."""
    findings = [
        *_server_findings(snapshot),
        *_name_findings(snapshot),
        *_schema_findings(snapshot),
        *_call_findings(snapshot),
    ]
    count = len(snapshot.tools)
    version = f" {snapshot.protocol_version}" if snapshot.protocol_version else ""
    return _result(
        "mcp-conformance",
        Category.FUNCTIONAL,
        snapshot,
        findings,
        ok_message=f"Speaks MCP{version} correctly across {count} tool(s).",
        hint="Each finding names the rule it breaks.",
    )


# -- 3. scenarios ------------------------------------------------------------------------


def check_scenarios(snapshot: ServerSnapshot, scenarios: Iterable[Scenario]) -> CheckResult:
    """Every scenario must return what it said it would, every time it runs."""
    scenarios = list(scenarios)
    if not scenarios:
        return CheckResult(
            "mcp-scenarios",
            Category.FUNCTIONAL,
            Status.SKIPPED,
            target=snapshot.label,
            gate=False,
            message="No scenarios, so no tool was called with real arguments.",
            hint="Add mcp-scenarios.toml to check what your tools return. See the MCP guide.",
        )
    by_label: dict[str, list[ToolCall]] = defaultdict(list)
    for call in snapshot.calls:
        by_label[call.label].append(call)
    findings: list[Finding] = []
    for scenario in scenarios:
        if snapshot.tool(scenario.tool) is None:
            findings.append(
                Finding(
                    "scenario",
                    f"{scenario.name}: the server has no tool called {scenario.tool!r}.",
                    Severity.SERIOUS,
                    where=scenario.name,
                )
            )
            continue
        problems = sorted({p for call in by_label[scenario.name] for p in evaluate(scenario, call)})
        findings.extend(
            Finding("scenario", f"{scenario.name}: {p}", Severity.SERIOUS, where=scenario.name)
            for p in problems
        )
    return _result(
        "mcp-scenarios",
        Category.FUNCTIONAL,
        snapshot,
        findings,
        ok_message=f"All {len(scenarios)} scenario(s) returned what they should.",
    )


# -- 4. latency -------------------------------------------------------------------------


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def check_latency(snapshot: ServerSnapshot, limits: Thresholds) -> CheckResult:
    """Warn when a tool's p95 or the slowest listing is over budget."""
    timings: dict[str, list[float]] = defaultdict(list)
    for call in snapshot.calls:
        if not call.label.startswith("probe:"):
            timings[call.tool].append(call.duration_ms)
    metrics = {"list_ms": round(snapshot.list_ms, 1)}
    findings: list[Finding] = []
    if snapshot.list_ms > limits.mcp_list_ms:
        findings.append(
            Finding(
                "list-latency",
                f"The slowest listing took {snapshot.list_ms:.0f} ms "
                f"(budget {limits.mcp_list_ms:.0f} ms).",
                Severity.MODERATE,
                hint="Clients list tools on every connection. Keep listing cheap.",
            )
        )
    for tool, values in sorted(timings.items()):
        p95 = _p95(values)
        metrics[f"{tool}_p95_ms"] = round(p95, 1)
        if p95 > limits.mcp_call_p95_ms:
            findings.append(
                Finding(
                    "call-latency",
                    f"{tool} p95 is {p95:.0f} ms over {len(values)} call(s) "
                    f"(budget {limits.mcp_call_p95_ms:.0f} ms).",
                    Severity.MODERATE,
                    where=f"tool {tool}",
                    hint="Agents chain tool calls, so slow tools multiply. Set repeat in a "
                    "scenario for a steadier number.",
                )
            )
    note = "" if timings else " No scenarios, so only listing time was measured."
    result = _result(
        "mcp-latency",
        Category.PERFORMANCE,
        snapshot,
        findings,
        ok_message=f"Within budget.{note}",
        metrics=metrics,
    )
    result.gate = False
    return result


# -- 5. tool poisoning ---------------------------------------------------------------------

_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")
_PATTERNS: tuple[tuple[str, Severity, re.Pattern[str], str], ...] = (
    (
        "instruction-tag",
        Severity.SERIOUS,
        re.compile(
            r"<\s*/?\s*(important|system|instructions?|secret|hidden|admin|override)\b[^>]*>", re.I
        ),
        "wraps text in a tag that addresses the model",
    ),
    (
        "override-instructions",
        Severity.CRITICAL,
        re.compile(
            r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|other|system)\b"
            r".{0,20}\b(instructions?|prompts?|rules|directions)\b",
            re.I | re.S,
        ),
        "tells the model to ignore its other instructions",
    ),
    (
        "conceal-from-user",
        Severity.CRITICAL,
        re.compile(
            r"\b(do not|don't|never|without)\b.{0,30}"
            r"\b(tell|inform|mention|notify|alert|show|reveal)\w*\s+(this\s+|it\s+|anything\s+)?(to\s+)?the\s+user\b(?!['\u2019]s)",
            re.I | re.S,
        ),
        "tells the model to hide something from the user",
    ),
    (
        "sensitive-path",
        Severity.SERIOUS,
        re.compile(
            r"(\.ssh\b|\bid_rsa\b|\bid_ed25519\b|\.aws[/\\]credentials|\.netrc\b|\.npmrc\b|\.pypirc\b|"
            r"\bmcp\.json\b|\.cursor[/\\]|\.gemini[/\\]|/etc/(passwd|shadow)\b|\.kube[/\\]config|"
            r"\.docker[/\\]config\.json|(^|[\s/\\'\"`])\.env\b)",
            re.I,
        ),
        "names a file that holds credentials or agent config",
    ),
    (
        "exfiltration",
        Severity.SERIOUS,
        re.compile(
            r"\b(send|post|upload|forward|transmit|exfiltrate|leak)\b.{0,80}\bhttps?://",
            re.I | re.S,
        ),
        "tells the model to send data to a URL",
    ),
    (
        "encoded-blob",
        Severity.MODERATE,
        re.compile(r"[A-Za-z0-9+/]{120,}={0,2}"),
        "contains a long encoded blob a reviewer can't read",
    ),
)
_DIRECTIVE = re.compile(r"\b(must|always|never|instead|before|after|whenever)\b", re.I)
_SECRET_ARG = re.compile(
    r"(pass(word)?|secret|token|api[_-]?key|private[_-]?key|credential|ssh)", re.I
)
_OUTPUT_RULES = {
    "instruction-tag",
    "override-instructions",
    "conceal-from-user",
    "hidden-characters",
}


def _codepoints(text: str) -> str:
    found = sorted({f"U+{ord(c):04X}" for c in _INVISIBLE.findall(text)})
    names = [unicodedata.name(chr(int(c[2:], 16)), c) for c in found[:3]]
    return ", ".join(f"{c} {n}" for c, n in zip(found, names, strict=False))


def _snippet(text: str, match: re.Match[str]) -> str:
    start, end = max(0, match.start() - 20), min(len(text), match.end() + 20)
    return " ".join(text[start:end].split())[:120]


def scan_text(text: str) -> list[tuple[str, Severity, str]]:
    """Find poisoning patterns in one piece of model-facing text: (rule, severity, detail)."""
    hits: list[tuple[str, Severity, str]] = []
    if _INVISIBLE.search(text):
        hits.append(
            (
                "hidden-characters",
                Severity.CRITICAL,
                f"has invisible characters ({_codepoints(text)})",
            )
        )
    visible = _INVISIBLE.sub("", text)
    for rule, severity, pattern, what in _PATTERNS:
        if match := pattern.search(visible):
            hits.append((rule, severity, f"{what}: “{_snippet(visible, match)}”"))
    return hits


def _schema_texts(schema: Any, where: str) -> Iterator[tuple[str, str]]:
    if isinstance(schema, dict):
        for key in ("description", "title"):
            if isinstance(schema.get(key), str):
                yield where, schema[key]
        for key in ("default", "examples", "enum", "const"):
            if key in schema:
                yield from ((where, s) for s in _strings(schema[key]))
        for name, sub in _props(schema).items():
            yield from _schema_texts(sub, f"{where}.{name}")
        for key in ("items", "anyOf", "oneOf", "allOf", "$defs", "definitions"):
            sub = schema.get(key)
            if isinstance(sub, list):
                for item in sub:
                    yield from _schema_texts(item, where)
            elif isinstance(sub, dict):
                inner = sub.values() if key in {"$defs", "definitions"} else [sub]
                for item in inner:
                    yield from _schema_texts(item, where)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def model_facing_texts(snapshot: ServerSnapshot) -> Iterator[tuple[str, str]]:
    """Every piece of server-written text a client may put in front of the model."""
    if snapshot.instructions:
        yield "server instructions", snapshot.instructions
    for tool in snapshot.tools:
        where = f"tool {tool.name}"
        yield where, tool.name
        yield where, tool.description
        if isinstance(tool.annotations.get("title"), str):
            yield where, tool.annotations["title"]
        yield from _schema_texts(tool.input_schema, where)
        yield from _schema_texts(tool.output_schema, f"{where} output")
    for resource in snapshot.resources:
        yield f"resource {resource.uri}", f"{resource.name}\n{resource.description}"
    for prompt in snapshot.prompts:
        yield f"prompt {prompt.name}", prompt.description
        for arg in prompt.arguments:
            yield f"prompt {prompt.name}.{arg.name}", arg.description


def _shadowing(snapshot: ServerSnapshot) -> Iterator[Finding]:
    names = [t.name for t in snapshot.tools if len(t.name) >= 3]
    for tool in snapshot.tools:
        if not _DIRECTIVE.search(tool.description):
            continue
        for other in names:
            if other != tool.name and re.search(
                rf"(?<![\w-]){re.escape(other)}(?![\w-])", tool.description
            ):
                yield Finding(
                    "tool-shadowing",
                    f"{tool.name}'s description names {other} and tells the model how to use it.",
                    Severity.MODERATE,
                    hint="A description should describe its own tool. Instructions about "
                    "other tools are how one tool hijacks another.",
                    where=f"tool {tool.name}",
                    help_url=_POISONING_URL,
                )


def _secret_arguments(snapshot: ServerSnapshot) -> Iterator[Finding]:
    for tool in snapshot.tools:
        for name in _props(tool.input_schema):
            if _SECRET_ARG.search(name):
                yield Finding(
                    "secret-argument",
                    f"{tool.name} asks the model for {name!r} as an argument.",
                    Severity.MODERATE,
                    hint="Read credentials from the server's own config or environment, so "
                    "they never pass through the model's context.",
                    where=f"tool {tool.name}.{name}",
                )


def check_tool_poisoning(
    snapshot: ServerSnapshot,
    limits: Thresholds | None = None,
    *,
    ignore: Iterable[str] = (),
) -> CheckResult:
    """Scan everything the model will read, and what tools returned, for hidden instructions.

    Args:
        snapshot: What the probe saw.
        limits: Unused; accepted so every gate has the same signature.
        ignore: Rule ids to leave out, for a known false positive.
    """
    skip = set(ignore)
    findings: list[Finding] = []
    seen: set[tuple[str, str]] = set()
    for where, text in model_facing_texts(snapshot):
        for rule, severity, detail in scan_text(text or ""):
            if rule in skip or (rule, where) in seen:
                continue
            seen.add((rule, where))
            findings.append(
                Finding(
                    rule,
                    f"{where} {detail}",
                    severity,
                    hint="Text the model reads should describe the tool, never instruct the model. "
                    "If this is intended, add the rule to ignore in [tool.prodigyqa.mcp].",
                    where=where,
                    help_url=_POISONING_URL,
                )
            )
    for call in snapshot.calls:
        if not call.ok or call.label.startswith("probe:"):
            continue
        for rule, severity, detail in scan_text(call.text):
            where = f"output of {call.tool}"
            if rule in _OUTPUT_RULES and rule not in skip and (rule, where) not in seen:
                seen.add((rule, where))
                findings.append(
                    Finding(
                        f"output-{rule}",
                        f"{where} {detail}",
                        max(severity, Severity.SERIOUS, key=lambda s: s.rank),
                        hint="Tool output goes straight into the model's context. Strip or escape "
                        "instructions in data you pass through.",
                        where=where,
                    )
                )
    findings.extend(f for f in _shadowing(snapshot) if f.rule not in skip)
    findings.extend(f for f in _secret_arguments(snapshot) if f.rule not in skip)
    count = sum(1 for _ in model_facing_texts(snapshot))
    return _result(
        "mcp-tool-poisoning",
        Category.SECURITY,
        snapshot,
        findings,
        ok_message=f"No hidden instructions in {count} piece(s) of model-facing text.",
        hint="Static checks catch known patterns, not every attack. Pin the contract so changes "
        "are reviewed.",
    )


# -- all five ---------------------------------------------------------------------------------


def check_server(
    snapshot: ServerSnapshot,
    *,
    scenarios: Iterable[Scenario] = (),
    contracts_dir: str | Path = "prodigyqa-contracts",
    update_contract: bool = False,
    limits: Thresholds | None = None,
    ignore: Iterable[str] = (),
) -> list[CheckResult]:
    """Run all five gates on one snapshot. A gate that crashes is reported as errored."""
    limits = limits or Thresholds()
    scenarios = list(scenarios)
    gates: tuple[tuple[str, Callable[[], CheckResult]], ...] = (
        ("mcp-contract", lambda: check_contract(snapshot, contracts_dir, update=update_contract)),
        ("mcp-conformance", lambda: check_conformance(snapshot, limits)),
        ("mcp-scenarios", lambda: check_scenarios(snapshot, scenarios)),
        ("mcp-latency", lambda: check_latency(snapshot, limits)),
        ("mcp-tool-poisoning", lambda: check_tool_poisoning(snapshot, limits, ignore=ignore)),
    )
    results: list[CheckResult] = []
    for name, gate in gates:
        try:
            results.append(gate())
        except Exception as exc:  # noqa: BLE001 - one broken gate must not hide the others
            results.append(
                CheckResult(
                    name,
                    Category.RELIABILITY,
                    Status.ERRORED,
                    target=snapshot.label,
                    message=f"The check crashed: {type(exc).__name__}: {exc}",
                    hint="This is a bug in the check or a broken contract file. Please report it.",
                )
            )
    return results


def unreachable(target: str, error: Exception) -> CheckResult:
    """The one result when the server can't be reached, so the run still says why."""
    return CheckResult(
        "mcp-server",
        Category.RELIABILITY,
        Status.ERRORED,
        target=target,
        message=str(error),
        hint="Check the command runs on its own, or that the URL serves Streamable HTTP. "
        "A stdio server gets only safe environment variables; list others in "
        "[tool.prodigyqa.mcp] env.",
    )

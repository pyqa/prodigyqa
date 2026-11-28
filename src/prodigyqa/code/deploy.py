"""``deploy-files``: Kubernetes manifests and Dockerfiles that are safe to ship.

Three kinds of incident start in deploy files: a service that eats a node's
memory and takes its neighbours down, a deploy that pulls a different image
than the one that was tested, and traffic sent to a pod that isn't ready.
This check reads Kubernetes manifests (any YAML with ``apiVersion`` and
``kind``) and Dockerfiles, and reports:

``no-memory-limit`` (serious)
    A container with no memory limit can use all of the node's memory.
``no-cpu-request`` (moderate)
    Without a CPU request the scheduler can't place the pod sensibly.
``no-readiness-probe`` (moderate)
    A long-running container gets traffic before it can serve it.
``privileged`` (serious)
    A privileged container has full access to the host.
``floating-image`` (moderate)
    An image with no tag, or ``latest``, can change between test and deploy.
``runs-as-root`` (moderate, Dockerfiles)
    The final image has no ``USER``, so the app runs as root.

Helm chart templates are skipped; check the rendered output with
``helm template . > rendered.yaml`` if you want them covered.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from prodigyqa.code._common import result
from prodigyqa.code.config_files import _is_chart_template
from prodigyqa.code.files import read_text
from prodigyqa.results import Category, CheckResult, Finding, Severity

NAME = "deploy-files"
HELP = "https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/"
_LONG_RUNNING = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet"}
_WORKLOADS = {*_LONG_RUNNING, "Pod", "Job", "CronJob"}
_FROM = re.compile(r"^FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", re.IGNORECASE)


def _get(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def _pod_spec(doc: dict[str, Any]) -> Any:
    kind = doc.get("kind")
    if kind == "Pod":
        return doc.get("spec")
    if kind == "CronJob":
        return _get(doc, "spec", "jobTemplate", "spec", "template", "spec")
    return _get(doc, "spec", "template", "spec")


def floating(image: str) -> bool:
    """Whether an image reference can point at a different image tomorrow."""
    if "@sha256:" in image or "$" in image:
        return False
    last = image.rsplit("/", 1)[-1]
    return ":" not in last or last.endswith(":latest")


def _manifest(doc: dict[str, Any], where: str) -> list[Finding]:
    kind = str(doc.get("kind"))
    spec = _pod_spec(doc)
    if not isinstance(spec, dict):
        return []
    name = _get(doc, "metadata", "name") or kind
    found: list[Finding] = []

    def add(rule: str, severity: Severity, container: str, message: str, hint: str) -> None:
        found.append(
            Finding(
                rule,
                f"{kind} {name}, container {container}: {message}",
                severity,
                hint=hint,
                where=where,
                help_url=HELP,
            )
        )

    for group in ("initContainers", "containers"):
        for container in spec.get(group) or []:
            if not isinstance(container, dict):
                continue
            cname = str(container.get("name", "?"))
            image = str(container.get("image", ""))
            if image and floating(image):
                add(
                    "floating-image",
                    Severity.MODERATE,
                    cname,
                    f"image {image} has no fixed tag.",
                    "Pin a version tag or a digest, like app:1.4.2 or app@sha256:...",
                )
            if _get(container, "securityContext", "privileged") is True:
                add(
                    "privileged",
                    Severity.SERIOUS,
                    cname,
                    "runs privileged, with full access to the host.",
                    "Remove privileged: true and grant only the capabilities it needs.",
                )
            if group != "containers":
                continue
            if not _get(container, "resources", "limits", "memory"):
                add(
                    "no-memory-limit",
                    Severity.SERIOUS,
                    cname,
                    "has no memory limit.",
                    "Set resources.limits.memory, like 512Mi, from what it uses under load.",
                )
            if not _get(container, "resources", "requests", "cpu"):
                add(
                    "no-cpu-request",
                    Severity.MODERATE,
                    cname,
                    "has no CPU request.",
                    "Set resources.requests.cpu, like 250m.",
                )
            if kind in _LONG_RUNNING and not container.get("readinessProbe"):
                add(
                    "no-readiness-probe",
                    Severity.MODERATE,
                    cname,
                    "has no readiness probe, so it gets traffic before it is ready.",
                    "Add a readinessProbe that checks the app can serve, not just that it runs.",
                )
    return found


def _manifests(name: str, text: str) -> tuple[bool, list[Finding]]:
    import yaml

    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return False, []  # config-files reports it
    found: list[Finding] = []
    seen = False
    for doc in docs:
        if isinstance(doc, dict) and doc.get("apiVersion") and doc.get("kind") in _WORKLOADS:
            seen = True
            found += _manifest(doc, name)
    return seen, found


_NOT = frozenset(
    {".md", ".txt", ".rst", ".py", ".json", ".yaml", ".yml", ".toml", ".sh", ".j2", ".bak"}
)


def is_dockerfile(path: Path) -> bool:
    """Whether a file is a Dockerfile or Containerfile by its name."""
    lower = path.name.lower()
    if lower.endswith(".dockerfile") or lower in ("dockerfile", "containerfile"):
        return True
    # Dockerfile.dev is one; Dockerfile.md or dockerfile.py is about one.
    return lower.startswith(("dockerfile.", "containerfile.")) and path.suffix.lower() not in _NOT


def _dockerfile(name: str, text: str) -> list[Finding]:
    lines = re.sub(r"\\\r?\n", " ", text).splitlines()
    stages: set[str] = set()
    found: list[Finding] = []
    user = ""
    froms = 0
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        match = _FROM.match(line)
        if match:
            froms += 1
            image, alias = match[1], match[2]
            user = ""
            if image.lower() != "scratch" and image not in stages and floating(image):
                found.append(
                    Finding(
                        "floating-image",
                        f"FROM {image} has no fixed tag, so rebuilds can pull a different base.",
                        Severity.MODERATE,
                        hint="Pin a version tag or a digest, like python:3.13-slim.",
                        where=f"{name}:{number}",
                    )
                )
            if alias:
                stages.add(alias)
        elif line.upper().startswith("USER "):
            user = line[5:].strip()
    if froms and user.split(":")[0] in ("", "root", "0"):
        found.append(
            Finding(
                "runs-as-root",
                "The final image has no USER, so the app runs as root.",
                Severity.MODERATE,
                hint="Add a non-root user, like: RUN useradd -r app, then USER app.",
                where=name,
            )
        )
    return found


def check_deploy_files(
    root: Path, files: list[Path], *, ignore: tuple[str, ...] = ()
) -> list[CheckResult]:
    """Check Kubernetes manifests and Dockerfiles. Skipped when the project has neither."""
    try:
        import yaml  # noqa: F401
    except ImportError:
        has_yaml = False
    else:
        has_yaml = True
    findings: list[Finding] = []
    checked = 0
    for path in files:
        name = path.as_posix()
        if is_dockerfile(path):
            text = read_text(root / path)
            if text is not None:
                checked += 1
                findings += _dockerfile(name, text)
        elif has_yaml and path.suffix.lower() in (".yaml", ".yml"):
            if _is_chart_template(path, root):
                continue
            text = read_text(root / path)
            if text is None or "apiVersion" not in text:
                continue
            seen, found = _manifests(name, text)
            checked += seen
            findings += found
    if not checked:
        return []
    findings = [f for f in findings if f.rule not in ignore]
    return [
        result(
            NAME,
            Category.RELIABILITY,
            findings,
            target=str(root),
            passed=f"All {checked} manifest(s) and Dockerfile(s) set limits, probes and tags.",
            problem="deploy problem(s)",
            hint="Each finding names the workload and container, and says what to set.",
            files=checked,
        )
    ]

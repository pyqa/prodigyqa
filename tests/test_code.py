"""The checks that read the project itself, with no app running.

Credentials in these tests are built from pieces at run time, so the file
itself never holds one and the repository's own secret check stays green.
"""

from __future__ import annotations

import json
import subprocess
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from prodigyqa.code import CHECKS, check_code
from prodigyqa.code import files as code_files
from prodigyqa.code.config_files import check_config_files
from prodigyqa.code.deploy import check_deploy_files, floating, is_dockerfile
from prodigyqa.code.environments import check_environments, environment_of
from prodigyqa.code.migrations import check_migrations
from prodigyqa.code.secrets import check_secrets
from prodigyqa.code.vulnerabilities import (
    check_vulnerabilities,
    http_fetch,
    locked_packages,
    query,
)
from prodigyqa.config import CodeConfig, ConfigError, load_config
from prodigyqa.results import CheckResult, Severity, Status

AWS = "AKIA" + "Q7RZ" * 4
PASSWORD = "s3cr3" + "tpw"
KEY_HEADER = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"
GITHUB = "ghp_" + "a1B2" * 9


def write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run(root: Path, check: Any, **kwargs: Any) -> CheckResult:
    found: list[CheckResult] = check(root, code_files.project_files(root), **kwargs)
    assert len(found) == 1
    return found[0]


def rules(check: CheckResult) -> list[str]:
    return [f.rule for f in check.findings]


# --- which files are read ---------------------------------------------------------------


def test_project_files_skip_tool_folders_big_files_and_excludes(tmp_path: Path) -> None:
    write(tmp_path, "app.yaml", "a: 1\n")
    write(tmp_path, "node_modules/x/package.json", "{}")
    write(tmp_path, ".venv/lib/site.toml", "")
    write(tmp_path, "fixtures/bad.json", "{")
    (tmp_path / "huge.json").write_bytes(b" " * (code_files.MAX_BYTES + 1))
    found = code_files.project_files(tmp_path, ("fixtures/*",))
    assert found == [Path("app.yaml")]


def git(root: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed arguments in a temp folder
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, ".gitignore", "build/\n")
    write(tmp_path, "old.sql", "select 1;\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "first")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    return tmp_path


def test_in_git_only_tracked_and_new_unignored_files_are_read(repo: Path) -> None:
    write(repo, "build/out.json", "{")
    write(repo, "new.json", "{}")
    assert code_files.project_files(repo) == [Path(".gitignore"), Path("new.json"), Path("old.sql")]


def test_changed_files_are_the_ones_this_branch_added_or_changed(repo: Path) -> None:
    write(repo, "committed.sql", "x")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "second")
    write(repo, "untracked.sql", "y")
    assert code_files.changed_files(repo, {}) == {"committed.sql", "untracked.sql"}
    assert code_files.base_ref(repo, {"GITHUB_BASE_REF": "nope"}) is not None


def test_changed_files_is_none_without_a_base(tmp_path: Path) -> None:
    assert code_files.changed_files(tmp_path, {}) is None
    git(tmp_path, "init", "-q")
    assert code_files.changed_files(tmp_path, {}) is None


def test_binary_files_are_not_read(tmp_path: Path) -> None:
    (tmp_path / "blob.json").write_bytes(b"\x00\x01{")
    assert code_files.read_text(tmp_path / "blob.json") is None
    assert code_files.read_text(tmp_path / "missing") is None


# --- config-files -----------------------------------------------------------------------


def test_config_files_pass_when_everything_parses(tmp_path: Path) -> None:
    write(tmp_path, "a.json", '{"a": [1, 2]}')
    write(tmp_path, ".vscode/settings.json", '{\n  // a comment\n  "a": 1,\n}')
    write(tmp_path, "b.toml", "a = 1\n")
    write(tmp_path, "c.yaml", "a: true\nb: 'yes'\nc: 08:30\n---\nd: 1\n")
    write(tmp_path, "chart/Chart.yaml", "name: x\n")
    write(tmp_path, "chart/templates/d.yaml", "{{ if .Values.x }}\n")
    check = run(tmp_path, check_config_files)
    assert check.status is Status.PASSED, check.findings
    assert check.metrics["files"] == 5


def test_config_files_find_syntax_errors_duplicates_and_surprising_yaml(tmp_path: Path) -> None:
    write(tmp_path, "a.json", '{\n  "a": 1,\n  "a": 2\n}')
    write(tmp_path, "b.json", '{\n  "a": \n}')
    write(tmp_path, "c.toml", "a = 1\na = 2\n")
    write(tmp_path, "d.yaml", "a: 1\na: 2\n")
    write(tmp_path, "e.yaml", "country: NO\nport: 22:22\nmode: 0755\n")
    write(tmp_path, "f.yaml", "a: [\n")
    check = run(tmp_path, check_config_files)
    assert check.status is Status.FAILED
    by_where = {f.where: f.rule for f in check.findings}
    assert by_where["a.json:3"] == "duplicate-key"
    assert by_where["b.json:3"] == "syntax"
    assert by_where["c.toml:2"] == "syntax"
    assert by_where["d.yaml:2"] == "duplicate-key"
    assert by_where["f.yaml:2"] == "syntax"
    surprising = [f for f in check.findings if f.rule == "ambiguous-value"]
    assert {f.where for f in surprising} == {"e.yaml:1", "e.yaml:2", "e.yaml:3"}
    assert all(f.help_url for f in surprising)
    assert check.findings[0].severity is Severity.CRITICAL


def test_config_files_ignore_rules(tmp_path: Path) -> None:
    write(tmp_path, "e.yaml", "country: NO\n")
    assert run(tmp_path, check_config_files, ignore=("ambiguous-value",)).status is Status.PASSED


def test_yaml_is_counted_as_not_read_without_pyyaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "yaml", None)
    write(tmp_path, "a.yaml", "a: 1\n")
    check = run(tmp_path, check_config_files)
    assert check.status is Status.WARNED
    assert "1 YAML file(s) were not read" in check.message
    assert "prodigyqa[code]" in check.hint


# --- deploy-files -----------------------------------------------------------------------

GOOD_DEPLOYMENT = """\
apiVersion: apps/v1
kind: Deployment
metadata: {name: web}
spec:
  template:
    spec:
      containers:
        - name: web
          image: ghcr.io/acme/web:1.4.2
          resources:
            requests: {cpu: 100m, memory: 128Mi}
            limits: {memory: 256Mi}
          readinessProbe: {httpGet: {path: /ready, port: 8080}}
"""

BAD_DEPLOYMENT = """\
apiVersion: v1
kind: ConfigMap
metadata: {name: settings}
---
apiVersion: batch/v1
kind: CronJob
metadata: {name: nightly}
spec:
  jobTemplate:
    spec:
      template:
        spec:
          initContainers:
            - {name: setup, image: busybox, securityContext: {privileged: true}}
          containers:
            - name: job
              image: acme/job:latest
"""


def test_deploy_files_pass_for_a_careful_deployment_and_dockerfile(tmp_path: Path) -> None:
    write(tmp_path, "k8s/web.yaml", GOOD_DEPLOYMENT)
    write(
        tmp_path,
        "Dockerfile",
        "FROM python:3.13-slim AS build\nRUN pip install \\\n  x\n"
        "FROM build\nFROM scratch\nUSER 1000\n",
    )
    check = run(tmp_path, check_deploy_files)
    assert check.status is Status.PASSED, check.findings


def test_deploy_files_find_what_takes_production_down(tmp_path: Path) -> None:
    write(tmp_path, "k8s/job.yaml", BAD_DEPLOYMENT)
    write(tmp_path, "docker/api.dockerfile", "FROM --platform=linux/amd64 node\nUSER root\n")
    check = run(tmp_path, check_deploy_files)
    assert check.status is Status.FAILED
    assert sorted(rules(check)) == sorted(
        [
            "floating-image",  # busybox
            "privileged",
            "floating-image",  # acme/job:latest
            "no-memory-limit",
            "no-cpu-request",
            "floating-image",  # node
            "runs-as-root",
        ]
    )
    assert "no-readiness-probe" not in rules(check)  # jobs end, so they need no probe


def test_long_running_workloads_need_a_readiness_probe(tmp_path: Path) -> None:
    write(tmp_path, "web.yaml", GOOD_DEPLOYMENT.replace("          readinessProbe", "          #"))
    assert rules(run(tmp_path, check_deploy_files)) == ["no-readiness-probe"]


def test_a_project_without_deploy_files_has_no_deploy_check(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", "a: 1\n")
    assert check_deploy_files(tmp_path, code_files.project_files(tmp_path)) == []


@pytest.mark.parametrize(
    ("image", "expected"),
    [
        ("nginx", True),
        ("nginx:latest", True),
        ("registry:5000/nginx", True),
        ("nginx:1.27", False),
        ("nginx@sha256:abc", False),
        ("${IMAGE}", False),
    ],
)
def test_floating_images(image: str, expected: bool) -> None:
    assert floating(image) is expected


def test_dockerfile_names() -> None:
    assert is_dockerfile(Path("Dockerfile"))
    assert is_dockerfile(Path("Containerfile"))
    assert is_dockerfile(Path("Dockerfile.dev"))
    assert is_dockerfile(Path("web.dockerfile"))
    assert not is_dockerfile(Path("Dockerfile.md"))
    assert not is_dockerfile(Path("docker-compose.yaml"))


# --- migration-safety -------------------------------------------------------------------

ALEMBIC = """\
def upgrade():
    op.drop_column("users", "nickname")


def downgrade():
    op.drop_table("users")
"""


def test_new_migrations_that_destroy_data_fail(repo: Path) -> None:
    write(repo, "migrations/0002.sql", "-- DROP TABLE kept_in_a_comment\nDROP TABLE orders;\n")
    write(repo, "alembic/versions/0003.py", ALEMBIC)
    write(repo, "migrations/0004.sql", "ALTER TABLE t DROP CONSTRAINT c;\nALTER TABLE t DROP x;\n")
    files = code_files.project_files(repo)
    [check] = check_migrations(repo, files, code_files.changed_files(repo, {}))
    assert check.status is Status.FAILED
    assert [f.where for f in check.findings] == [
        "alembic/versions/0003.py:2",
        "migrations/0002.sql:2",
        "migrations/0004.sql:2",
    ]


def test_old_and_allowed_migrations_are_left_alone(repo: Path) -> None:
    write(repo, "migrations/0001.sql", "DROP TABLE legacy;\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "old migration")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, "migrations/0002.sql", "TRUNCATE audit;\n")
    files = code_files.project_files(repo)
    changed = code_files.changed_files(repo, {})
    [check] = check_migrations(repo, files, changed, allow=("migrations/0002.sql",))
    assert check.status is Status.PASSED
    [check] = check_migrations(repo, files, changed, ignore=("destructive-migration",))
    assert check.status is Status.PASSED


def test_without_a_base_every_migration_is_read_and_only_warns(tmp_path: Path) -> None:
    write(tmp_path, "db/migrate/1_drop.rb", "remove_column :users, :name\n")
    [check] = check_migrations(tmp_path, code_files.project_files(tmp_path), None)
    assert check.status is Status.WARNED
    assert not check.gate
    assert "Every migration was read" in check.message
    assert check_migrations(tmp_path, [Path("app.py")], None) == []


# --- environment-isolation --------------------------------------------------------------


def test_non_live_config_pointing_at_production_is_found(tmp_path: Path) -> None:
    write(
        tmp_path,
        "config/staging.yaml",
        "# db: prod-db.acme.internal\n"
        "prod.cache.enabled: true\n"
        "db: postgres://app@prod-db.acme.internal:5432/app\n"
        "queue: amqp://queue.staging.acme.internal\n"
        "search: search.prd.acme.io\n",
    )
    write(tmp_path, ".env.test", "PAYMENTS_KEY=live-merchant-42\n")
    write(tmp_path, "config/production.yaml", "db: prod-db.acme.internal\n")
    check = run(tmp_path, check_environments, markers=("live-merchant-42",))
    assert check.status is Status.FAILED
    assert [(f.where, f.rule) for f in check.findings] == [
        (".env.test:1", "live-setting"),
        ("config/staging.yaml:3", "live-host"),
        ("config/staging.yaml:5", "live-host"),
    ]
    quiet = run(
        tmp_path,
        check_environments,
        ignore_hosts=("prod-db.acme.internal", "search.prd.acme.io"),
        ignore=("live-setting",),
    )
    assert quiet.status is Status.PASSED


def test_environment_names() -> None:
    assert environment_of(Path("deploy/staging/values.yaml")) == "staging"
    assert environment_of(Path("config.dev.json")) == "dev"
    assert environment_of(Path(".env.local")) == "local"
    assert environment_of(Path("config/production.yaml")) is None
    assert environment_of(Path("tests/test_app.py")) is None


def test_no_non_live_config_means_no_check(tmp_path: Path) -> None:
    write(tmp_path, "app.yaml", "db: prod-db\n")
    assert check_environments(tmp_path, code_files.project_files(tmp_path)) == []


# --- secrets ----------------------------------------------------------------------------


def test_committed_credentials_fail_and_are_never_shown_whole(tmp_path: Path) -> None:
    write(tmp_path, "deploy.sh", f"export AWS_ACCESS_KEY_ID={AWS}\n")
    write(
        tmp_path,
        "src/client.py",
        f'TOKEN = "{GITHUB}"\nDB = "postgres://app:' + PASSWORD + '@db"\n',
    )
    write(tmp_path, "keys/id", KEY_HEADER + "\n")
    check = run(tmp_path, check_secrets)
    assert check.status is Status.FAILED
    assert sorted(rules(check)) == [
        "aws-access-key",
        "github-token",
        "password-in-url",
        "private-key",
    ]
    text = json.dumps([f.message for f in check.findings])
    assert AWS not in text
    assert GITHUB not in text
    assert PASSWORD not in text
    assert "AKIA..." in text


def test_placeholders_allow_markers_and_lock_files_are_not_secrets(tmp_path: Path) -> None:
    write(
        tmp_path,
        "README.md",
        "AKIAIOSFODNN7EXAMPLE\n"
        "postgres://user:${DB_PASSWORD}@db/app\n"
        "postgres://user:password@localhost/app\n"
        'url = f"postgres://{user}:{password}@{host}/app"\n'
        "url = 'mysql://%(user)s:%(password)s@db' % settings\n"
        "DATABASE_URL=postgres://app:$DB_PASSWORD@db/app\n"
        f"{AWS}  # prodigyqa:allow\n",
    )
    write(tmp_path, "package-lock.json", f'"{AWS}"')
    write(tmp_path, "bundle.min.js", AWS)
    check = run(tmp_path, check_secrets)
    assert check.status is Status.PASSED, check.findings
    assert check.metrics["files"] == 1


def test_secret_rules_can_be_ignored(tmp_path: Path) -> None:
    write(tmp_path, "a.txt", AWS)
    assert run(tmp_path, check_secrets, ignore=("aws-access-key",)).status is Status.PASSED


# --- dependency-vulnerabilities ---------------------------------------------------------

UV_LOCK = """\
version = 1
[[package]]
name = "myapp"
version = "0.1.0"
source = { editable = "." }

[[package]]
name = "jinja2"
version = "3.1.2"
source = { registry = "https://pypi.org/simple" }
"""

PACKAGE_LOCK = {
    "lockfileVersion": 3,
    "packages": {
        "": {"name": "web", "version": "1.0.0"},
        "node_modules/lodash": {"version": "4.17.20"},
        "node_modules/@acme/ui": {"version": "2.0.0"},
        "packages/local": {"link": True},
    },
}

GHSA = {
    "id": "GHSA-h5c8-rqwp-cp95",
    "summary": "Jinja vulnerable to HTML attribute injection.",
    "aliases": ["CVE-2024-22195", "PYSEC-2024-1"],
    "database_specific": {"severity": "MODERATE"},
    "affected": [
        {
            "package": {"name": "jinja2", "ecosystem": "PyPI"},
            "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.1.3"}]}],
        }
    ],
}
PYSEC = {
    "id": "PYSEC-2024-1",
    "aliases": ["GHSA-h5c8-rqwp-cp95"],
    "affected": [{"package": {"name": "jinja2"}, "ecosystem_specific": {"severity": "HIGH"}}],
}
LODASH = {
    "id": "GHSA-35jh-r3h4-6jhm",
    "summary": "Command injection in lodash",
    "database_specific": {"severity": "HIGH"},
    "affected": [{"package": {"name": "lodash"}, "ranges": [{"events": [{"introduced": "0"}]}]}],
}


class FakeOSV:
    """Answers like api.osv.dev for the packages above."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, url: str, body: dict[str, Any] | None) -> Any:
        self.calls.append(url)
        if body is not None:
            answers = {
                "jinja2": ["GHSA-h5c8-rqwp-cp95", "PYSEC-2024-1"],
                "lodash": ["GHSA-35jh-r3h4-6jhm"],
            }
            return {
                "results": [
                    {"vulns": [{"id": v} for v in answers.get(q["package"]["name"], [])]}
                    for q in body["queries"]
                ]
            }
        vid = url.rsplit("/", 1)[-1]
        return {v["id"]: v for v in (GHSA, PYSEC, LODASH)}[vid]


def lock_project(root: Path) -> None:
    write(root, "uv.lock", UV_LOCK)
    write(root, "web/package-lock.json", json.dumps(PACKAGE_LOCK))
    write(
        root,
        "requirements-dev.txt",
        "# tools\npytest==8.3.0 ; python_version > '3'\nrequests[socks] == 2.31.0 \\\n"
        "    --hash=sha256:abc\nruff>=0.6\n-e .\n",
    )
    write(
        root,
        "poetry.lock",
        '[[package]]\nname = "flask"\nversion = "3.0.0"\n\n'
        '[[package]]\nname = "local"\nversion = "1"\nsource = { type = "directory" }\n',
    )
    write(root, "pylock.toml", '[[packages]]\nname = "Jinja2"\nversion = "3.1.2"\n')
    write(
        root,
        "Cargo.lock",
        '[[package]]\nname = "serde"\nversion = "1.0.0"\n'
        'source = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
        '[[package]]\nname = "mycrate"\nversion = "0.1.0"\n',
    )


def test_every_lock_file_kind_is_read(tmp_path: Path) -> None:
    lock_project(tmp_path)
    write(tmp_path, "broken/poetry.lock", "[[")
    write(tmp_path, "broken/package-lock.json", "{")
    packages, read = locked_packages(tmp_path, code_files.project_files(tmp_path))
    assert len(read) == 8
    assert sorted((p.ecosystem, p.name, p.version) for p in packages) == [
        ("PyPI", "flask", "3.0.0"),
        ("PyPI", "jinja2", "3.1.2"),  # pylock's Jinja2 is the same package
        ("PyPI", "pytest", "8.3.0"),
        ("PyPI", "requests", "2.31.0"),
        ("crates.io", "serde", "1.0.0"),
        ("npm", "@acme/ui", "2.0.0"),
        ("npm", "lodash", "4.17.20"),
    ]


def test_npm_lockfile_version_1_is_read(tmp_path: Path) -> None:
    old = {"dependencies": {"a": {"version": "1.0.0", "dependencies": {"b": {"version": "2"}}}}}
    write(tmp_path, "package-lock.json", json.dumps(old))
    packages, _ = locked_packages(tmp_path, code_files.project_files(tmp_path))
    assert sorted(p.name for p in packages) == ["a", "b"]


def test_known_vulnerabilities_fail_with_the_fixed_version(tmp_path: Path) -> None:
    lock_project(tmp_path)
    fake = FakeOSV()
    [check] = check_vulnerabilities(tmp_path, code_files.project_files(tmp_path), fetch=fake)
    assert check.status is Status.FAILED
    assert check.message == "2 known vulnerabilit(ies) in 7 locked package(s)."
    jinja, lodash = check.findings  # worst first, then by file
    assert lodash.severity is Severity.SERIOUS
    assert lodash.hint.startswith("No fixed version yet")
    assert lodash.where == "web/package-lock.json"
    # The GHSA and PYSEC records are one advisory, rated at the worse of the two.
    assert jinja.rule == "GHSA-h5c8-rqwp-cp95"
    assert jinja.severity is Severity.SERIOUS
    assert jinja.hint == "Upgrade jinja2 to 3.1.3 or later."
    assert jinja.help_url == "https://osv.dev/vulnerability/GHSA-h5c8-rqwp-cp95"
    assert check.metrics["packages"] == 7
    assert len(fake.calls) == 4  # one batch query, then each advisory once


def test_advisories_can_be_ignored_by_any_of_their_ids(tmp_path: Path) -> None:
    lock_project(tmp_path)
    files = code_files.project_files(tmp_path)
    [check] = check_vulnerabilities(
        tmp_path, files, ignore=("CVE-2024-22195", "GHSA-35jh-r3h4-6jhm"), fetch=FakeOSV()
    )
    assert check.status is Status.PASSED
    assert check.message == "None of the 7 locked package(s) has a known vulnerability."


def test_no_lock_file_skips_and_no_network_errors(tmp_path: Path) -> None:
    [skipped] = check_vulnerabilities(tmp_path, [], fetch=FakeOSV())
    assert skipped.status is Status.SKIPPED
    lock_project(tmp_path)

    def offline(url: str, body: dict[str, Any] | None) -> Any:
        raise urllib.error.URLError("no route to host")

    [errored] = check_vulnerabilities(tmp_path, code_files.project_files(tmp_path), fetch=offline)
    assert errored.status is Status.ERRORED
    assert "no route to host" in errored.message
    assert "skip" in errored.hint


def test_large_projects_are_queried_in_batches() -> None:
    from prodigyqa.code.vulnerabilities import Package

    packages = [Package("PyPI", f"p{i}", "1", "uv.lock") for i in range(1500)]
    sizes: list[int] = []

    def fake(url: str, body: dict[str, Any] | None) -> Any:
        assert body is not None
        sizes.append(len(body["queries"]))
        return {"results": [{} for _ in body["queries"]]}

    assert query(packages, fake) == {}
    assert sizes == [1000, 500]


def test_http_fetch_posts_json(monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    sent: list[Any] = []

    class Response(io.BytesIO):
        def __enter__(self) -> Response:
            return self

        def __exit__(self, *args: object) -> None:
            pass

    def urlopen(request: Any, timeout: float) -> Response:
        sent.append((request.get_method(), request.full_url, request.data))
        return Response(b'{"ok": true}')

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert http_fetch("https://api.osv.dev/v1/querybatch", {"queries": []}) == {"ok": True}
    assert http_fetch("https://api.osv.dev/v1/vulns/X", None) == {"ok": True}
    assert sent[0] == ("POST", "https://api.osv.dev/v1/querybatch", b'{"queries": []}')
    assert sent[1][0] == "GET"


# --- all together -----------------------------------------------------------------------


def test_check_code_runs_every_check_that_has_something_to_read(tmp_path: Path) -> None:
    lock_project(tmp_path)
    write(tmp_path, "k8s/web.yaml", GOOD_DEPLOYMENT)
    write(tmp_path, "migrations/1.sql", "create table t (id int);\n")
    write(tmp_path, "config/dev.env", "DB=localhost\n")
    results = check_code(tmp_path, fetch=FakeOSV())
    assert [c.name for c in results] == list(CHECKS)
    assert all(c.duration_s >= 0 for c in results)


def test_check_code_honours_skip_and_reports_a_broken_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> list[CheckResult]:
        raise RuntimeError("boom")

    monkeypatch.setattr("prodigyqa.code.run.check_secrets", broken)
    settings = CodeConfig(skip=("dependency-vulnerabilities",))
    results = {c.name: c for c in check_code(tmp_path, settings)}
    assert "dependency-vulnerabilities" not in results
    assert results["secrets"].status is Status.ERRORED
    assert "boom" in results["secrets"].message
    assert results["config-files"].status is Status.PASSED


def test_check_code_on_a_missing_folder_errors(tmp_path: Path) -> None:
    [check] = check_code(tmp_path / "nope")
    assert check.status is Status.ERRORED


def test_the_code_table_is_read_and_checked(tmp_path: Path) -> None:
    write(
        tmp_path,
        "prodigyqa.toml",
        '[code]\nexclude = "fixtures/*"\nskip = ["secrets"]\nlive_markers = ["db.live"]\n',
    )
    config = load_config(tmp_path)
    assert config.code == CodeConfig(
        exclude=("fixtures/*",), skip=("secrets",), live_markers=("db.live",)
    )
    write(tmp_path, "prodigyqa.toml", "[code]\nskp = []\n")
    with pytest.raises(ConfigError, match="unknown code key"):
        load_config(tmp_path)
    write(tmp_path, "prodigyqa.toml", "code = 1\n")
    with pytest.raises(ConfigError, match="code must be a table"):
        load_config(tmp_path)

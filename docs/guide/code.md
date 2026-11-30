---
title: "Checking config, containers and dependencies"
description: "Check a project's files with no app running: config syntax, Kubernetes and Dockerfile risks, destructive migrations, committed keys and vulnerable dependencies."
---

# Checking the project's files

Most incidents start in a file, not in the code you tested: a config value
that isn't what it looks like, a container with no memory limit, a migration
that drops a column the old release still reads, a staging file that points
at the production database, a key someone committed. These checks read the
project and catch those before they ship. No app has to be running.

```bash
pip install 'prodigyqa[code]'   # pyyaml, to read YAML; everything else is built in

prodigyqa check --code
```

With nothing else set up, plain `prodigyqa check` does the same thing, so a
new project gets a useful first run with no config at all. To check files,
pages and tests in one run and one report, add `--code` to the rest:

```bash
prodigyqa check https://staging.example.com --tests tests/ --code
```

## The six checks

| Check | Category | Fails on | Warns on |
| --- | --- | --- | --- |
| `config-files` | reliability | JSON, TOML or YAML that doesn't parse; a key written twice | YAML values that aren't what they look like (`NO` is false, `22:22` is a number) |
| `deploy-files` | reliability | A privileged container; a container with no memory limit | Floating image tags; no CPU request; no readiness probe on a long-running workload; a Dockerfile that runs as root |
| `migration-safety` | reliability | A new or changed migration that drops a table or column, or truncates one | |
| `environment-isolation` | security | Test or staging config with a value you listed as live | Test or staging config with a host whose name says production |
| `secrets` | security | A committed credential: cloud, GitHub, GitLab, Slack, Stripe, Google, Anthropic, npm and PyPI keys, private keys, passwords in URLs | |
| `dependency-vulnerabilities` | security | A locked package with a high or critical known vulnerability | Lower-rated ones |

Every finding names the file and line, says what goes wrong and how to fix
it. A check with nothing to read, like `deploy-files` in a project with no
Kubernetes manifests or Dockerfiles, is left out of the report instead of
showing as passed.

### Which files are read

In a git checkout, the files git tracks plus new ones it doesn't ignore, so
`.venv`, `node_modules` and build output stay out. Outside git, every file
under the folder except those tool folders. Files over 2 MB and binary files
are skipped. To leave more out:

```toml
[tool.prodigyqa.code]
exclude = ["tests/fixtures/*", "vendor/**"]
```

### Config files

YAML is the usual surprise. In YAML 1.1, which most tools still use, `NO`,
`off` and `on` are booleans, `0755` is an octal number and `22:22` is
1342 in base 60. Quote the value if you mean the text. JSON with comments
(like `.vscode/settings.json`) is accepted. Helm chart templates aren't YAML
until they're rendered, so they're skipped: check them with
`helm template . > rendered.yaml` and `prodigyqa check --code`.

### Deploy files

These are the settings Kubernetes' own docs ask for, because each one, left
out, has taken production down somewhere:

- **A memory limit** on every container, so one leak can't starve its node.
- **A CPU request**, so the scheduler places the pod where it fits.
- **A readiness probe** on Deployments, StatefulSets and DaemonSets, so
  traffic only reaches pods that can serve it. Jobs end, so they need none.
- **A fixed image tag or digest**, so a restart can't pull a different build.
- **Not privileged, not root.**

### Migrations

A migration that drops a column breaks the release still running while the
new one rolls out, and the data can't come back. Only the migrations this
branch adds or changes are read: on a pull request, against the target
branch; locally, against `origin/HEAD`, `origin/main` or `origin/master`.
Outside a branch, every migration is read and problems only warn.

The safe way is expand, then contract: stop using the column in one release,
drop it in a later one. When that later one comes, allow it:

```toml
[tool.prodigyqa.code]
allow_destructive = ["migrations/0042_drop_nickname.py"]
```

Folders it recognises: `migrations/`, `alembic/versions/`, `db/migrate/`,
`flyway/`, `liquibase/` and `db/changelog/`, for SQL, Alembic, Django, Rails,
Flyway and Liquibase. Undo steps (`downgrade`, `down`) are not counted.

### Environments

A file is a test or staging file when its path says so: `config/staging.yaml`,
`.env.test`, `values-dev.yaml`. A host in it whose name has `prod`,
`production` or `prd` as a part warns. To fail on the exact things that are
only ever live, list them:

```toml
[tool.prodigyqa.code]
live_markers = ["db-main.acme.internal", "acct_live_"]
ignore_hosts = ["search.prod.acme.io"]   # shared and read-only, on purpose
```

### Secrets

Only formats that can't be anything else are matched, so there are no
guesses from how random a string looks. The value is never shown whole: a
finding says `AKIA...`. Placeholders such as `${DB_PASSWORD}`,
`{{ .Values.password }}`, `<password>` and `AKIAIOSFODNN7EXAMPLE` are not
secrets. A real key found here must be rotated: deleting the line leaves it
in git history. A test value that matches on purpose can carry
`prodigyqa:allow` on its line.

### Dependency vulnerabilities

The lock files are read, so every package is checked at the version you
actually install, transitive ones too:

| File | Ecosystem |
| --- | --- |
| `uv.lock`, `poetry.lock`, `pylock.toml`, pinned `requirements*.txt` | PyPI |
| `package-lock.json` | npm |
| `Cargo.lock` | crates.io |

Each version is looked up in the [OSV database](https://osv.dev), which
gathers GitHub's, PyPA's, npm's, RustSec's and others' advisories. One batch
request covers the whole project, and only package names and versions are
sent, never code. Each finding has the fixed version and a link to the
advisory. With no lock file the check is skipped and says why. With no
network it errors: allow `api.osv.dev` in CI, or leave it out with
`skip = ["dependency-vulnerabilities"]`.

## Leaving things out

Every key is optional.

```toml
[tool.prodigyqa.code]
exclude = ["tests/fixtures/*"]        # files not to read
ignore = ["floating-image", "GHSA-h5c8-rqwp-cp95"]   # rule or advisory ids
skip = ["deploy-files"]               # whole checks
allow_destructive = []                # migrations whose drops are planned
live_markers = []                     # text that only appears in live config
ignore_hosts = []                     # hosts that look live but aren't
```

An advisory can be ignored by any of its ids, CVE included. Write down why
next to it: an ignored finding is a decision someone will ask about.

## Not covered yet

- Container images (the packages inside a built image). Use `osv-scanner
  scan image` or Trivy for those today.
- Go and Maven lock files.
- Terraform, CloudFormation and other infrastructure-as-code policies beyond
  the settings above. Checkov covers those in depth.

## In CI

```yaml
- run: pip install 'prodigyqa[code]'
- run: prodigyqa check --code --report prodigyqa-report
```

On a pull request in GitHub Actions, `GITHUB_BASE_REF` is set, so migrations
are compared with the target branch. Fetch enough history for the merge base
with `actions/checkout`'s `fetch-depth: 0`.

# 0015. Check the project's files with built-in, precise rules and the OSV API

- Status: Accepted
- Date: 2026-11-28

## Context

The page, MCP and API checks all need something running. Many of the
problems that reach production don't: config that doesn't parse or doesn't
mean what it looks like, containers deployed without limits or probes,
migrations that drop what the running release still reads, test config that
points at production, committed credentials, and dependencies with known
vulnerabilities. Each can be found by reading files. The strategy
asks that one command check every NFR with nothing to set up, so a project
should get these checks with no config and no extra tools.

What public sources say (checked 2026-11-28):

- The OSV API answers `POST /v1/querybatch` with the advisory ids for up to
  1000 package versions at once, and `GET /v1/vulns/{id}` with each record,
  including aliases, affected ranges and the fixed version. It needs no key.
  OSV gathers GitHub, PyPA, npm, RustSec, Go and others' advisories.
- `osv-scanner` (v2) does the same from lock files and container images, as
  a Go binary. `pip-audit` (2.10) covers Python only; `uv audit` is a preview.
- Betterleaks, the successor to Gitleaks (MIT), finds secrets with regexes
  plus entropy; it ships as a binary, including a PyPI wrapper still in
  release candidates. detect-secrets' last release was in 2024.
- Checkov (3.4, Apache-2.0) has deep policies for Kubernetes, Terraform,
  CloudFormation and Dockerfiles, and pulls in 52 dependencies.
- Kubernetes' "Resource Management for Pods and Containers" and "Configure
  Liveness, Readiness and Startup Probes" pages ask for memory limits, CPU
  requests and readiness probes; its image docs warn against `:latest`.
- YAML 1.1 resolves `yes`, `no`, `on`, `off` to booleans and `0755`, `1:30`
  to numbers (yaml.org's type pages); PyYAML follows it.

## Decision

`prodigyqa check --code [DIR]` runs six checks on the project's files, and
plain `prodigyqa check` runs them when nothing else is set up. They are
built in, in pure Python: `config-files`, `deploy-files`, `migration-safety`,
`environment-isolation`, `secrets` and `dependency-vulnerabilities`. Only
the YAML reader is an extra (`code`, pyyaml); without it, YAML files are
counted as not read and the check warns.

- **Precise rules only.** Secrets match formats that can't be anything else,
  with no entropy guesses, so a finding is worth stopping for. A value is
  never printed whole.
- **Vulnerabilities from the OSV API**, called directly with one batch
  request, from the lock files of uv, Poetry, PEP 751, pip, npm and Cargo.
  Aliases (a GHSA and a PYSEC for one advisory) are merged and rated at the
  worse severity. With no network the check errors and says how to allow or
  skip it.
- **Only what changed, where it matters.** Migrations are read only when the
  branch adds or changes them, against the pull request's target branch; with
  no base they are all read and only warn.
- **A check with nothing to read is left out**, rather than shown as passed.
  The vulnerability check is the exception: no lock file is `skipped`, with a
  hint to commit one.
- A check that crashes is one `errored` result; the others still run.

We don't bundle Checkov, Betterleaks or osv-scanner. Each would add a large
dependency tree or a downloaded binary to every install, for depth most
projects don't need on their first run. They can run alongside, or later
behind an extra with their own ADR.

## Consequences

- A project gets six useful checks from `pip install prodigyqa` and one
  command, in the same report and verdict as everything else.
- The rules are ours to keep current: new credential formats, new lock file
  versions. Each rule has its own id, so a false positive can be ignored in
  `[tool.prodigyqa.code] ignore` without losing the rest.
- Package names and versions leave the machine for `api.osv.dev`. Code never
  does. Teams with no outbound network skip that check.
- Not covered yet: packages inside container images, Go and Maven lock files,
  and infrastructure-as-code policy beyond the Kubernetes and Dockerfile
  settings above.

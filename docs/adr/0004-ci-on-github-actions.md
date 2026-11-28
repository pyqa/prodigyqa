# 0004. Run CI on GitHub Actions with a hardened, pinned setup

- Status: Accepted
- Date: 2026-11-28

## Context

1.x used Travis CI on travis-ci.org, which shut down in 2021, and only ran
flake8. Its `.travis.yml` also held a PyPI password in plain text, so anyone
who cloned the repository could read it.

Supply-chain attacks on CI are now common. GitHub's own security guidance and
the zizmor auditor recommend: pin third-party actions to a full commit SHA,
give the token read-only permissions by default, do not persist checkout
credentials, and publish to PyPI with Trusted Publishing (OIDC) rather than
stored passwords or tokens.

## Decision

- Delete `.travis.yml`. Removing the file does **not** revoke the password; it
  must be rotated on PyPI (and 2FA turned on), because it stays in git history.
- `ci.yml` runs four kinds of check on every push and pull request:
  ruff lint and format, strict mypy, the test suite on Linux, macOS and
  Windows for Python 3.11 to 3.14, and a build that installs the wheel in a
  clean environment.
- Every action is pinned to a commit SHA with the version in a comment, the
  workflow token is `contents: read`, and checkout never persists credentials.
- zizmor audits our workflow files in the lint job.
- Dependabot proposes weekly, grouped updates for actions and the uv lockfile,
  with a 7-day cooldown so brand-new releases settle before we take them.
- Releases will publish through PyPI Trusted Publishing from a separate,
  manually approved workflow; no PyPI secret is stored anywhere.

## Consequences

- A contributor sees one green or red build per pull request.
- Pinned SHAs need Dependabot to stay current; that is why it is enabled.
- The test matrix (12 jobs) is wide; if it gets slow we will trim macOS and
  Windows to the oldest and newest Python.

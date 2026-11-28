# Contributing to prodigyqa

Thanks for helping. This page gets you from clone to a green pull request.

## Set up

You need [uv](https://docs.astral.sh/uv/). It installs the right Python for you.

```bash
git clone https://github.com/pyqa/prodigyqa && cd prodigyqa
git switch 2.0
uv sync --extra ui                 # library, dev tools and the browser extra
uv run playwright install chromium # only for browser tests
```

## Check your change

These are the same commands CI runs:

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run coverage run -m pytest -n auto -m "not ui" && uv run coverage combine && uv run coverage report
uv run pytest -m ui            # real-browser tests
uv run pytest examples         # the examples still run
```

Coverage must stay at 90% or more. Browser tests skip locally when Chromium
is missing and fail in CI.

## Make the change

- Keep the engineer at ease: a new feature should need no new config to be
  useful, and every error message should say how to fix it.
- Every check returns a `CheckResult`. A check that can't measure something
  skips with the reason; it never passes silently.
- Never record secrets in evidence: no cookie values, query strings,
  authorization headers or page HTML.
- Write a test that fails without your change.
- Big decisions get an [ADR](docs/adr/README.md) in the same pull request.

## Commit

Use [Conventional Commits](https://www.conventionalcommits.org/):
`feat(nfr): ...`, `fix(ui): ...`, `docs: ...`, `ci: ...`. Keep commits small
and logical, and say why in the body. Add a line to
[CHANGELOG.md](CHANGELOG.md) under "Unreleased".

## Release

Maintainers only. A release is one tag; the
[release workflow](.github/workflows/release.yml) does the rest.

1. Set `version` in `pyproject.toml`, and rename "Unreleased" in
   [CHANGELOG.md](CHANGELOG.md) to `## [X.Y.Z] - YYYY-MM-DD`, with a fresh
   empty "Unreleased" above it. Merge that to `master`.
2. Tag the merge commit with the bare version and push the tag:

   ```bash
   git tag -a 2.0.1 -m "2.0.1" && git push origin 2.0.1
   ```

3. The workflow checks the tag matches `pyproject.toml` and the changelog,
   builds and checks the package, then waits for a maintainer to approve the
   `pypi` environment. On approval it publishes to PyPI with Trusted
   Publishing (no token is stored), with signed attestations, and creates the
   GitHub release with that version's changelog section as its notes.

PyPI never takes the same version twice. If something is wrong after
publishing, fix it and release the next patch version.

## Report a security problem

Please don't open a public issue. Use GitHub's private vulnerability reporting
on this repository.

# 0010. Publish the docs with Zensical on GitHub Pages

- Status: Accepted
- Date: 2026-11-28

## Context

The docs need a site that engineers can search and agents can read, built
from the Markdown already in `docs/`, and published from CI. 1.x used a
Jekyll theme (`_config.yml`) over the README. Material for MkDocs, the usual
choice for Python projects, is in maintenance mode, with its team building
Zensical as the successor. Zensical reads Markdown with the same extensions,
uses a TOML config, and documents a GitHub Pages workflow. GitHub's own
`upload-pages-artifact` and `deploy-pages` actions publish a built folder
without a `gh-pages` branch.

## Decision

- Build with Zensical from `zensical.toml`, pinned in a `docs` dependency
  group in `uv.lock`, in strict mode so a broken link fails the build.
- `.github/workflows/docs.yml` builds on every pull request and on pushes to
  `2.0`, and deploys only from `2.0`. Actions are pinned to commit SHAs; the
  build job can only read the repository, and only the deploy job gets
  `pages: write` and `id-token: write`.
- `docs/llms.txt` is copied to the site root as `/llms.txt`.
- The Jekyll `_config.yml` is removed.

## Consequences

- One source for docs: the Markdown in the repository, reviewed in the same
  pull request as the code.
- Zensical is young (0.1 on 2026-11-28); if it stalls, the same Markdown and
  extensions build with MkDocs.
- A maintainer must set Settings > Pages > Source to "GitHub Actions" once.

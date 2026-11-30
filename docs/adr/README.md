---
title: "Architecture decision records"
description: "Why prodigyqa 2.0 is built the way it is: the architecture decision records behind its pytest plugin, Playwright and Selenium backends and checks."
---

# Architecture decision records

Each big choice in prodigyqa 2.0 is written down as a short record, so that
people and coding agents can see *why* the code looks the way it does before
they change it.

| # | Decision | Status |
|---|----------|--------|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-rewrite-as-2-0.md) | Treat 2.0 as a rewrite that keeps the name and the thesis | Accepted |
| [0003](0003-packaging-uv-and-python-3-11.md) | Package with pyproject.toml and uv, support Python 3.11+ | Accepted |
| [0004](0004-ci-on-github-actions.md) | Run CI on GitHub Actions with a hardened, pinned setup | Accepted |
| [0005](0005-one-result-model.md) | One result model for tests, NFR checks and evals | Accepted |
| [0006](0006-pytest-plugin-core.md) | Be a pytest plugin, not a second test runner | Accepted |
| [0007](0007-playwright-backend.md) | Drive browsers with Playwright through pytest-playwright | Accepted; deferral of Selenium superseded by 0019 |
| [0008](0008-one-command-nfr-check.md) | Check every NFR from one page load, in one command | Accepted |
| [0009](0009-locator-files.md) | Named locators in files, with ambiguity as an error | Accepted |
| [0010](0010-docs-site-zensical.md) | Publish the docs with Zensical on GitHub Pages | Accepted |
| [0011](0011-mcp-server-testing.md) | Test MCP servers with five gates from one connection | Accepted |
| [0012](0012-executor-interface.md) | Run jobs through an executor interface, local first | Accepted |
| [0013](0013-prodigyqa-mcp-server.md) | Serve prodigyqa to coding agents over MCP | Accepted |
| [0014](0014-api-fuzzing.md) | Fuzz APIs from their spec with Schemathesis, safe methods first | Accepted |
| [0015](0015-project-file-checks.md) | Check the project's files with built-in, precise rules and the OSV API | Accepted |
| [0016](0016-data-comparison.md) | Compare data files with one function and no new dependency | Accepted |
| [0017](0017-site-crawl.md) | Crawl a site through the NFR check, with built-in link and spelling checks | Accepted |
| [0018](0018-observability-and-ai-cost.md) | Check observability from the page load, and meter AI cost in the tests | Accepted |
| [0019](0019-selenium-backend.md) | Add Selenium as a second browser backend, behind the same `ui` | Accepted |
| [0020](0020-cli-through-executors.md) | Let `prodigyqa check` run through an executor, with Docker built in | Accepted |
| [0021](0021-visual-check.md) | Check how pages look against approved baselines, with pixelmatch's algorithm in numpy | Accepted |
| [0022](0022-api-fixture.md) | Hand-written API tests on httpx, checked against the spec | Accepted |
| [0023](0023-file-checks.md) | Check downloads by their content, and read PDFs with pypdf | Accepted |
| [0024](0024-sign-in-once.md) | Sign in once per run, shared by every worker, with TOTP in the standard library | Accepted |
| [0025](0025-network-fakes.md) | Fake and watch network calls with each backend's own interception | Accepted |

## Writing a new record

1. Copy [`template.md`](template.md) to `NNNN-short-title.md` with the next number.
2. Fill in context, decision and consequences. Cite dated, public sources.
3. Add a row to the table above in the same pull request as the change it explains.

Records are never edited to change a decision. A new record supersedes an old
one and the old one's status becomes `Superseded by NNNN`.

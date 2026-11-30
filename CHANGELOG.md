# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Downloads and files: `ui.download(element)` catches the file a click
  downloads, on Playwright and on Selenium (locally or on a Grid), and returns
  a `File`. `prodigyqa.files.File` checks any file by its real type (an error
  page saved as `report.pdf` fails with the reason), size, name, PDF pages and
  text, Excel and text-file content, and zip entries. `File` is path-like, so
  `assert_same()` compares downloads. The new `pdf` extra adds pypdf (ADR 0023).
- Signing in: `@sign_in("admin")` registers how to sign in, and tests marked
  `@pytest.mark.signed_in("admin")` start signed in from a session saved once
  per run and shared by every pytest-xdist worker, on Playwright (storage state
  with IndexedDB) and Selenium (cookies and local storage through BiDi).
  `totp("ENV_NAME")` types TOTP two-step codes from a secret in the environment
  (ADR 0024).
- Network calls: `ui.network.fake(url, status=, json=, delay=, fail=)` answers
  a page's calls without reaching the site, and `calls()`, `failed()` and
  `expect()` check what the page sent. Playwright uses routes and Selenium uses
  WebDriver BiDi, so neither needs a proxy (ADR 0025).
- API tests: the `api` fixture is an httpx client for hand-written API tests,
  using the `[tool.prodigyqa.api]` settings (`base_url` or an in-process WSGI
  or ASGI `app`, `${NAME}` headers). Every response is checked against the
  OpenAPI spec in `specs`, failing the test at the call, and each test gets
  `api-contract` and `api-latency` checks. Responses have `expect_status`,
  `expect_json`, `expect_schema` and `expect_faster_than`, and
  `api.login_from(ui)` reuses the browser's sign-in. The `api` extra now
  includes httpx and jsonschema-rs. Replaces 1.x `ApiTester` (ADR 0022).
- Data comparison: `compare()` and `assert_same()` in `prodigyqa.data` list
  every difference between CSV, TSV, Excel, JSON and JSON Lines files, or rows
  in memory, by key or position, with tolerance and ignored columns or paths.
  `[[tool.prodigyqa.data]]` and `prodigyqa check --compare EXPECTED ACTUAL`
  add a `data-compare` check per pair. Replaces 1.x `FilesCompare` (ADR 0016).
- Site crawl: `prodigyqa check URL --crawl`, or `[tool.prodigyqa.crawl]`,
  checks every page the start page leads to on the same site, then a
  `broken-links` check (broken links on your site fail, on others warn) and a
  non-gating `spelling` check in the new `content` category, with the new
  `crawl` extra. Replaces 1.x `Spider` and `SpellChecker` (ADR 0017).
- Observability: every page checked gets an `observability` check that warns
  when the page or its own API returns no request id, or its API calls send no
  `traceparent` (ADR 0018).
- AI cost: with `--qa-nfr`, calls tests make to model APIs through httpx or
  requests are metered (provider, model, tokens; never prompts). The run gets
  an `ai-cost` check with totals, held to `budget_usd` and `tokens_per_test`
  in `[tool.prodigyqa.ai]`. Pages that call a model API from the browser fail
  their own `ai-cost` check (ADR 0018).
- Selenium backend: `backend = "selenium"`, `--qa-backend selenium` or
  `prodigyqa check URL --backend selenium` runs the same `ui` tests and NFR
  checks through Selenium and WebDriver BiDi, on Chrome, Edge or Firefox, on
  this machine or a Selenium Grid (`[tool.prodigyqa.selenium]`, the new
  `selenium` extra). Elements wait until they are ready and must match one
  element, so tests need no explicit waits (ADR 0019).
- Executors for the CLI: `prodigyqa check --executor NAME`, or
  `[tool.prodigyqa.executor]`, runs the whole check in a new process
  (`local`), a fresh container (`docker`, or Podman) or wherever a plugin
  registers under `prodigyqa.executors`, with the same report and exit codes.
  `get_executor()` now takes the executor's options (ADR 0020).
- Visual check: `visual.check("name")` in tests, and every page
  `prodigyqa check URL` loads once `prodigyqa-baselines/` exists, compares a
  screenshot with its approved baseline, with masks, a tolerance and the
  changes drawn in red in the report. It compares like pixelmatch, in numpy,
  so anti-aliasing doesn't count as a change. `--update-baselines` and
  `--qa-update-baselines` approve. `compare_images()` replaces 1.x
  `ImageCompare`. New `visual` extra (ADR 0021).

### Changed

- The observability and AI-cost checks no longer show as skipped and planned.
- The `visual` check is skipped only until baselines are approved, with how to
  approve them; `planned_checks()` is gone.
- Findability: each docs page has its own title and search description, every
  page carries social-card and Open Graph tags, the home page describes the
  project for search engines, and the README and package metadata say what
  prodigyqa tests in the words people search for. README links now work on
  PyPI too.

## [2.0.0] - 2026-11-28

A rewrite as a pytest plugin on Playwright. See the
[migration guide](docs/migration.md) if you use 1.x.

### Added

- The project is now licensed under the Apache License 2.0.
- MCP server testing: `prodigyqa check --mcp TARGET` runs five gates from one
  connection (contract, conformance, scenarios, latency and tool poisoning),
  with approved contracts in `prodigyqa-contracts/`, scenario files, the
  `mcp_server` fixture, `--qa-mcp` and `[tool.prodigyqa.mcp]`. Needs the new
  `mcp` extra (ADR 0011). Server commands split like the platform's shell,
  so quoted Windows paths work.
- API fuzzing: `prodigyqa check --api SPEC`, `--qa-api` and
  `[tool.prodigyqa.api]` send generated requests from an OpenAPI or GraphQL
  spec through Schemathesis and report four checks (server errors, auth,
  latency, conformance), each finding with a `curl` line. Only safe methods by
  default, `${NAME}` credentials kept off the command line, and in-process
  WSGI or ASGI apps. Needs the new `api` extra (ADR 0014).
- Project checks with no app running: `prodigyqa check --code [DIR]`, and
  plain `prodigyqa check` when nothing else is set up, read the project's own
  files for config that doesn't parse or has duplicate keys, Kubernetes and
  Dockerfile risks (no limits or probes, floating tags, root, privileged),
  migrations that drop data, test or staging config pointing at production,
  committed credentials, and locked dependencies with known vulnerabilities
  (from the OSV database). Settings go in `[tool.prodigyqa.code]`; the new
  `code` extra adds YAML (ADR 0015).
- `prodigyqa mcp`: prodigyqa as an MCP server for coding agents, with
  `run_tests`, `check`, `list_failures` and `get_failure` (ADR 0013).
- An executor interface (start, run, collect, stop) with a local executor that
  runs each job in a new process with a time limit; other backends register
  under the `prodigyqa.executors` entry-point group (ADR 0012).
- `prodigyqa check`: performance (LCP, CLS, TTFB, load), accessibility
  (axe-core, WCAG 2.2 AA), security (HTTPS, mixed content, cookies, OWASP
  headers) and reliability (page errors, console errors, failed requests) from
  one page load, with one report and one exit code. `--json` for scripts and
  agents.
- A pytest plugin that turns every test outcome into a check, with
  `--qa-report`, `--qa-profile` and `--qa-nfr`, and works with pytest-xdist.
- A self-contained HTML report that opens on what needs attention, plus
  `results.json` and `junit.xml`.
- The `ui` fixture on Playwright, with role, label, text and test-id locators
  and 1.x dict locators still accepted.
- Locator files in TOML, JSON, YAML, CSV or Excel, used as `ui["login.email"]`.
  Duplicate names and mixed strategies are errors at load (#25).
- Grouped, runnable examples (#40).
- A docs site at https://pyqa.github.io/prodigyqa/, built with Zensical and
  published by a GitHub Pages workflow, with `/llms.txt` for agents.
- `[tool.prodigyqa]` configuration with overridable thresholds.

- Releases publish from a version tag through PyPI Trusted Publishing, with
  signed attestations, after a maintainer approves; see CONTRIBUTING.md.

### Changed

- **Breaking:** 2.0 is a rewrite. Tests are plain pytest functions instead of
  `unittest.TestCase` subclasses. See the migration guide.
- **Breaking:** Python 3.11 or newer is required.
- Packaged with `pyproject.toml` and uv; CI moved from Travis to GitHub
  Actions with pinned actions and least-privilege tokens.

### Removed

- Selenium wrappers, the captcha reader and the 1.x modules. A test file that
  fails to import now fails the run instead of erroring at collection (#12).

[Unreleased]: https://github.com/pyqa/prodigyqa/compare/2.0.0...HEAD
[2.0.0]: https://github.com/pyqa/prodigyqa/compare/1.2.0...2.0.0

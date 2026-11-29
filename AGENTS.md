# AGENTS.md

Instructions for coding agents working in this repository, and for agents
that use prodigyqa to test someone else's project. Humans: see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Using prodigyqa in a project

- Install: `pip install 'prodigyqa[ui]' && playwright install chromium`
  (or `uv add --dev 'prodigyqa[ui]'`).
- Check pages and tests in one go, machine-readable:
  `prodigyqa check URL --tests tests/ --json`. Exit 0 passed, 1 failed,
  2 usage or setup problem (the fix is on stderr), 3 internal error.
- Parse stdout as `results.json` (schema in `docs/reference/cli.md`). Act on
  checks whose `status` is `failed`, `errored` or `warned`; each has a
  `message`, a `hint` and `findings` with `rule`, `where` and `help_url`.
- `skipped` means "not measured", never "fine". Don't report a skipped check
  as passing.
- Write tests as plain pytest functions with the `ui` fixture. Prefer
  `ui.find(role=..., name=...)`, then `label`, `placeholder`, `text`,
  `test_id`; use `css` or `xpath` last. Assert with `ui.expect(...)`; never
  add sleeps.
- Shared locators go in a locator file listed under `[tool.prodigyqa]
  locators`, used as `ui["group.name"]`. Never define a name twice.
- MCP servers: `prodigyqa check --mcp "<command or URL>" --json` (needs
  `prodigyqa[mcp]`). The first run writes `prodigyqa-contracts/<server>.json`;
  commit it. Never run `--update-contract` to make a failing `mcp-contract`
  pass unless the person asked for that change: the failure means clients
  break. Put tool expectations in `mcp-scenarios.toml`, and test tools in
  pytest with the `mcp_server` fixture (`call = mcp_server.call("tool",
  arg=1)`; check `call.ok` and `call.structured`).
- APIs: `prodigyqa check --api <spec URL or file> --json` (needs
  `prodigyqa[api]`), or `specs` in `[tool.prodigyqa.api]`. Each finding's
  `hint` is a `curl` line that reproduces it; fix the API or the spec, never
  add the code to `ignore` to make a run pass unless the person asked. Write
  credentials as `${NAME}` in `headers`, never as values. Don't set
  `methods = ["*"]` against an environment you can't reset.
- Project files, no app needed: `prodigyqa check --code --json`, or plain
  `prodigyqa check` when nothing else is configured. A `secrets` finding
  means rotate the key, then remove it; never add `prodigyqa:allow` to a real
  credential. A `migration-safety` failure means split the change (expand,
  then contract); add the file to `allow_destructive` only when the person
  says the drop is intended. Fix `dependency-vulnerabilities` by upgrading to
  the fixed version in the hint and updating the lock file.
- If the `prodigyqa` MCP server is connected (`prodigyqa mcp`), use its
  `run_tests` after each change and `get_failure` to read why a check failed,
  instead of parsing terminal output. Call `check` before you say you're done.

## Working on prodigyqa itself

### Setup and commands

```bash
uv sync --extra ui
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run coverage run -m pytest -n auto -m "not ui" && uv run coverage combine && uv run coverage report
uv run pytest -m ui        # needs: uv run playwright install chromium
uv run pytest examples
```

All of these must pass before you commit. Coverage floor is 90%.

### Layout

- `src/prodigyqa/results.py`: the one result model (`Run`, `CheckResult`,
  `Finding`, `Evidence`). Everything produces these.
- `src/prodigyqa/plugin.py`: the pytest plugin (`pytest11` entry point),
  `qa` and `ui` fixtures, `--qa-*` options.
- `src/prodigyqa/nfr/`: `visit.py` (evidence), `checks.py` (pure check
  functions), `probe.py` (Playwright listener), `browse.py` (URL runner).
- `src/prodigyqa/ui/`: locators, the `UI` class, locator files.
- `src/prodigyqa/mcp/`: `snapshot.py` (evidence), `session.py` (sync client),
  `probe.py` (one connection), `checks.py` (the five pure gates),
  `scenarios.py`, `run.py`, and `server.py` (`prodigyqa mcp`, the four tools
  for coding agents).
- `src/prodigyqa/api/`: `checks.py` (Schemathesis's JSON and JUnit reports
  to four pure checks) and `run.py` (builds the command and runs it).
  `tests/apis/shop.py` is a small API with known bugs for its tests.
- `src/prodigyqa/code/`: checks that read the project's files. `files.py`
  (which files, and what this branch changed), one module per check, each a
  pure function of the files, and `run.py`. `vulnerabilities.py` is the only
  one that uses the network (the OSV API); tests pass a fake `fetch`.
- `src/prodigyqa/executor.py`: the `Executor` contract (start, run, collect,
  stop) and `LocalExecutor`, which runs a job in a new process.
  `src/prodigyqa/container.py`: `DockerExecutor`, registered as `docker`.
- `src/prodigyqa/visual/`: `compare.py` (the `Comparer` protocol and
  `PixelmatchComparer`, pixelmatch's algorithm in numpy) and `check.py` (baselines, the `visual` check, URL shots).
- `src/prodigyqa/report/`: HTML, JSON and JUnit output.
- `src/prodigyqa/cli.py`, `src/prodigyqa/config.py`.
- `tests/` unit tests; `tests/browser/` real-browser tests (marked `ui`);
  `examples/` runnable examples; `docs/adr/` decisions.

### Rules

- Python 3.11+, strict mypy, ruff with the repo's config. Google-style
  docstrings on public code.
- Checks are pure functions `(PageVisit, Thresholds) -> CheckResult`. They
  must not touch the browser. Test them with hand-built `PageVisit`s. MCP
  gates take a `ServerSnapshot` the same way, and the probe must never call a
  tool that could change something.
- Tools of `prodigyqa mcp` take model input: no shell, test paths stay inside
  the project, nothing starting with `-` is a path, and every run has a time
  limit. Keep each tool either read-only or not, never both.
- API fuzzing sends only safe methods unless the config allows more, and never
  passes a header value on the command line: headers go in a temporary
  `schemathesis.toml` with `${NAME}` kept as written.
- Code checks use only precise rules, so a finding is worth acting on: no
  entropy guesses for secrets, and a check with nothing to read (no
  manifests, no migrations) returns no result at all. Never print a secret whole; show its first four characters.
- If a check can't measure something, return `Status.SKIPPED` with the reason.
- Never put secrets in evidence or reports: no cookie values, query strings,
  `Authorization` or `Set-Cookie` headers, or page HTML.
- Every user-facing error says how to fix it, with the exact command or key.
- New dependencies go in an extra unless the core needs them. The core
  depends only on pytest.
- A decision that changes behaviour or adds a dependency needs an ADR in
  `docs/adr/` (copy `template.md`, next number).
- Conventional Commits (`feat(nfr): ...`), small and logical, with a line in
  `CHANGELOG.md` under Unreleased.
- Workflows: pin actions to a full commit SHA with the version in a comment,
  keep `permissions` minimal, and keep `zizmor` clean.

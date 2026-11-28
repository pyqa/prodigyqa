# 0012. Run jobs through an executor interface, local first

- Status: Accepted
- Date: 2026-11-28

## Context

prodigyqa runs tests in-process today: `prodigyqa check --tests` calls
`pytest.main`. That is right for a person at a terminal, but three things
coming next need a run to happen somewhere else:

- The MCP server (ADR 0013) lives for hours while an agent edits code. Python
  caches imported modules, so an in-process run would keep testing the code the
  server imported first, not the code on disk now.
- The strategy's sandboxed runs (a Kubernetes Job per shard, a Firecracker
  microVM) must run the same job on another machine and bring back the same
  results.
- A test that hangs must be stopped without stopping its caller.

What public sources say (checked 2026-11-28):

- Python's `subprocess` docs: `Popen.wait(timeout=...)` raises
  `TimeoutExpired` and leaves the child running; the caller must kill it.
  `start_new_session=True` (POSIX) or `CREATE_NEW_PROCESS_GROUP` (Windows)
  puts the child in its own group so its own children can be stopped too.
- pytest exit codes: 0 all passed, 1 some failed, 2 interrupted (including
  collection errors), 3 internal error, 4 usage error, 5 no tests collected.
  Codes 1 and 5 are normal outcomes for a test run, not errors.
- Packaging entry points (`importlib.metadata.entry_points(group=...)`) are how
  pytest finds plugins (`pytest11`) and how other tools find backends.
- Testcontainers and Kubernetes Jobs share one lifecycle: create, run, collect
  logs and results, delete, with deletion guaranteed even after a failure.

## Decision

`prodigyqa.executor` defines a `Job` (tests or a `prodigyqa check`, its
arguments as a list with no shell, the project directory, the report
directory, extra environment variables and a time limit) and an `Executor`
protocol with four steps: `start(job)`, `run()`, `collect()` and `stop()`.
`execute(executor, job)` calls them in order and always calls `stop()`.
`collect()` must leave `report.html`, `results.json` and `junit.xml` in
`job.report_dir` and return an `Outcome`: the `Run`, the exit code, the tail of
the output, whether it timed out and how long it took.

`LocalExecutor` runs the job as `python -m pytest ... --qa-report=DIR` or
`python -m prodigyqa.cli check ... --report DIR` with the same interpreter, in
its own process group, with output captured to a file rather than a pipe so a
noisy test can't fill the pipe and block. It deletes the old `results.json`
first, so a run that writes none is never mistaken for the previous one. At
the time limit it stops the whole process tree.

Other backends register under the `prodigyqa.executors` entry-point group and
are found with `get_executor(name)`. We use our own group rather than
`pytest11`, because an executor is not a pytest plugin and must load without
starting pytest.

## Consequences

- Callers don't know where a job runs: the MCP server, and later the CLI and
  CI shards, ask for an executor by name and read the same `Run` back.
- A new process costs about half a second per run. That is the price of always
  testing the code on disk, and it buys the time limit and isolation.
- The step journal that lets a long explore run resume after a crash is not
  built yet. It will sit in the orchestrator above `execute`, not in each
  executor.
- A remote executor has to copy files back in `collect()`, so evidence that
  points at files (traces, screenshots) must use paths relative to the report
  directory.

# 0020. Let `prodigyqa check` run through an executor, with Docker built in

- Status: Accepted
- Date: 2026-11-29

## Context

ADR 0012 added the `Executor` contract and a local executor, and said the CLI
and CI shards would ask for executors by name later. The MCP server already
does. Three needs make the CLI next:

- A team wants every run to start from the same image, with the same browser
  and Python, whether it runs on a laptop or in CI.
- A long suite should be stopped at a time limit without leaving browsers or
  servers behind.
- A company with its own place to run things (a Kubernetes cluster, a device
  cloud) should plug that in without changing prodigyqa or the tests.

What we weighed (checked 2026-11-29):

- `docker run --rm` removes a container when its process ends, but not when
  the `docker` client is killed: the container keeps running until
  `docker rm -f NAME` removes it. So the time limit must remove the container
  by name, not only stop the client.
- `docker run -e NAME`, with no value, copies `NAME` from the client's own
  environment. Values then never appear on a command line or in `ps`.
- A bind mount writes files as the container's user. Running as the caller's
  user and group (`--user UID:GID`) keeps the report owned by the caller on
  Linux. Podman takes the same `run`, `rm -f`, `-v`, `-w`, `-e` and `--user`.
- Entry points take no arguments when they are found, so an executor with
  settings, like an image, needs them passed when it is made.

## Decision

- `prodigyqa check --executor NAME`, or `name` in `[tool.prodigyqa.executor]`,
  runs the whole check as one `Job(kind="check")` through that executor. The
  other keys of the table, like `image`, are passed to the executor as it is
  made: `get_executor(name, **options)`. `timeout_s` (30 minutes by default)
  limits the whole run.
- Without an executor nothing changes: the check runs in this process, as
  before. `--executor none` does the same when the config names one, and it is
  what the executor itself is given, so a check never hands itself on again.
- The CLI prints the summary from the `Run` the executor brings back, and
  exits with its verdict, so `--json`, the report and the exit codes are the
  same wherever it ran. When no results come back, it prints why (out of time,
  or the exit code) and the last of the output.
- `docker` ships with prodigyqa, registered through the same
  `prodigyqa.executors` entry-point group any package can use. It mounts the
  project at `/work`, runs there as the caller, passes environment variables
  by name only, and always removes its container by name. `engine = "podman"`
  uses Podman. `run_args` adds `docker run` arguments, like a network.
- The report directory must be inside the project, because the container sees
  only the project.

## Consequences

- One setting moves a team's checks into a container, or into a plugin's
  cluster, with the same report and exit codes.
- The image has to have Python, prodigyqa and, for browser checks, a browser.
  prodigyqa doesn't build or publish one.
- Output comes back when the job ends, not line by line. The last 8000
  characters are kept for when something goes wrong.
- A check from a subdirectory sees only that directory in the container. Run
  it from the project's root, where the config is.

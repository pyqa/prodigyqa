---
title: "Running checks in Docker and other executors"
description: "Run prodigyqa checks in a fresh Docker container so every machine renders the same pixels, or plug in an executor of your own."
---

# Where checks run

`prodigyqa check` runs in your terminal's process unless you say otherwise.
To run the whole check somewhere else, in a new process, a container or a
place a plugin adds, name an executor:

```bash
prodigyqa check --tests tests/ --executor docker
```

The report, the summary, `--json` and the exit codes are the same wherever it
ran.

| Executor | Runs the check |
| --- | --- |
| none (the default) | here, in this process |
| `local` | in a new Python process on this machine, stopped at the time limit |
| `docker` | in a fresh container from your image, removed when it ends |
| any other | wherever a plugin registers, like a Kubernetes cluster |

## In a container

```toml
[tool.prodigyqa.executor]
name = "docker"
image = "ghcr.io/acme/shop-tests:1.4"   # Python, prodigyqa and a browser
env = ["SHOP_TOKEN"]                    # passed in by name; the value stays in your environment
timeout_s = 1800                        # the default: 30 minutes for the whole run
```

The project is mounted at `/work` and the check runs there as you, so the
report lands in your report directory and stays yours. The report directory
must be inside the project, and you run the check from the project's root.

The image needs Python, prodigyqa, your test dependencies and, for browser
checks, a browser. One way is to start from Microsoft's Playwright Python
image and `pip install prodigyqa` on top.

To reach a server on your own machine, like `http://localhost:8000`, let the
container share its network:

```toml
run_args = ["--network", "host"]
```

`engine = "podman"` uses Podman, which takes the same commands. `python`
names the Python command in the image when it isn't `python`.

## Running here this once

When the config names an executor, `--executor none` runs the check in this
process, for example to debug a test.

## Adding your own

An executor is a class with `start(job)`, `run()`, `collect()` and `stop()`,
registered under the `prodigyqa.executors` entry point:

```toml
[project.entry-points."prodigyqa.executors"]
kubernetes = "acme_qa.kube:KubernetesExecutor"
```

The table's keys other than `name` and `timeout_s` are passed to it as
keyword arguments. `collect()` must leave `results.json` in the job's report
directory and return the `Run` it read. See
[ADR 0012](../adr/0012-executor-interface.md) for the contract and
[ADR 0020](../adr/0020-cli-through-executors.md) for how the CLI uses it.

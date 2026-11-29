"""The docker executor, with a fake ``docker`` on the PATH that records what it was asked."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from prodigyqa.container import DockerExecutor
from prodigyqa.executor import ExecutorError, Job, execute
from prodigyqa.results import Run, Status

# The fake engine writes its arguments to calls.jsonl. For "run", it writes the
# results file the real container would have written in the mounted project.
FAKE_ENGINE = f"""#!{sys.executable}
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
with open(here / "calls.jsonl", "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "token": os.environ.get("SHOP_TOKEN")}}) + "\\n")
if sys.argv[1] == "run":
    mount = sys.argv[sys.argv.index("-v") + 1].rsplit(":", 1)[0]
    report = sys.argv[sys.argv.index("--report") + 1]
    if os.environ.get("FAKE_ENGINE") == "slow":
        time.sleep(30)
    if os.environ.get("FAKE_ENGINE") == "no-image":
        print("Unable to find image 'nope:latest' locally")
        sys.exit(125)
    out = pathlib.Path(mount, report)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text({json.dumps(Run(target="in a box").to_json())})
    print("ran in the container")
"""


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if os.name == "nt":
        pytest.skip("the fake engine is a POSIX script")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "docker"
    fake.write_text(FAKE_ENGINE, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return bin_dir


def _calls(engine: Path) -> list[dict[str, object]]:
    lines = (engine / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_a_run_mounts_the_project_and_reads_the_results_back(
    tmp_path: Path, engine: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    value = "only-in-the-environment"
    monkeypatch.setenv("SHOP_TOKEN", value)
    project = tmp_path / "shop"
    project.mkdir()
    job = Job("check", ("--code",), cwd=project, report_dir=Path("out/report"), timeout_s=30)
    outcome = execute(DockerExecutor(image="shop-tests:1", env=["SHOP_TOKEN"]), job)

    assert outcome.exit_code == 0
    assert outcome.run is not None
    assert outcome.run.target == "in a box"
    assert outcome.run.verdict is Status.PASSED
    assert "ran in the container" in outcome.output
    run, remove = _calls(engine)
    argv = run["argv"]
    assert isinstance(argv, list)
    assert argv[:2] == ["run", "--rm"]
    assert f"{project.resolve()}:/work" in argv
    assert argv[argv.index("-w") + 1] == "/work"
    assert argv[argv.index("SHOP_TOKEN") - 1 : argv.index("SHOP_TOKEN") + 1] == ["-e", "SHOP_TOKEN"]
    assert value not in " ".join(argv)  # the value stays in the environment
    assert run["token"] == value
    image = argv.index("shop-tests:1")
    assert argv[image + 1 :] == [
        "python", "-m", "prodigyqa.cli", "check", "--code", "--report", "out/report",
    ]  # fmt: skip
    assert remove["argv"] == ["rm", "-f", argv[argv.index("--name") + 1]]


def test_a_stale_results_file_is_cleared_before_the_run(tmp_path: Path, engine: Path) -> None:
    (tmp_path / "r").mkdir()
    (tmp_path / "r" / "results.json").write_text("{}", encoding="utf-8")
    executor = DockerExecutor(image="x")
    executor.start(Job("check", cwd=tmp_path, report_dir=Path("r")))
    assert not (tmp_path / "r" / "results.json").exists()


def test_extra_run_args_and_another_engine(tmp_path: Path, engine: Path) -> None:
    (engine / "docker").rename(engine / "podman")
    executor = DockerExecutor(image="x", engine="podman", run_args=["--network", "host"])
    executor.start(Job("check", cwd=tmp_path, report_dir=Path(".")))
    argv = executor.command()
    assert argv[0] == "podman"
    assert argv[argv.index("x") - 2 : argv.index("x")] == ["--network", "host"]
    assert argv[-2:] == ["--report", "."]


def test_a_missing_image_comes_back_with_the_engine_output(
    tmp_path: Path, engine: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ENGINE", "no-image")
    outcome = execute(DockerExecutor(image="nope"), Job("check", cwd=tmp_path))
    assert outcome.run is None
    assert outcome.exit_code == 125
    assert "Unable to find image" in outcome.output


def test_a_run_that_takes_too_long_is_stopped_and_removed(
    tmp_path: Path, engine: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ENGINE", "slow")
    outcome = execute(DockerExecutor(image="x"), Job("check", cwd=tmp_path, timeout_s=0.5))
    assert outcome.timed_out
    assert outcome.run is None
    assert _calls(engine)[-1]["argv"][0] == "rm"  # type: ignore[index]


def test_settings_are_checked_before_anything_runs(tmp_path: Path, engine: Path) -> None:
    with pytest.raises(ExecutorError, match="needs an image"):
        DockerExecutor()
    with pytest.raises(ExecutorError, match="env must be a list"):
        DockerExecutor(image="x", env=[1])
    assert DockerExecutor(image="x", env="ONE").env == ("ONE",)
    with pytest.raises(ExecutorError, match="outside the project"):
        DockerExecutor(image="x").start(Job("check", cwd=tmp_path, report_dir=Path("/elsewhere")))
    with pytest.raises(ExecutorError, match="not installed"):
        DockerExecutor(image="x", engine="no-such-engine").start(Job("check", cwd=tmp_path))
    with pytest.raises(RuntimeError, match="Call start"):
        DockerExecutor(image="x").run()
    DockerExecutor(image="x").stop()  # nothing started, nothing to remove

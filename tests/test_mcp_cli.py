"""MCP testing from config, the command line and pytest, against a real stdio server."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from prodigyqa import cli
from prodigyqa.config import ConfigError, load_config

SERVER_SOURCE = textwrap.dedent(
    '''
    from mcp.server import MCPServer
    from mcp.types import ToolAnnotations

    srv = MCPServer("calc")

    @srv.tool(annotations=ToolAnnotations(read_only_hint=True))
    def add(a: int, b: int) -> int:
        """Add two whole numbers."""
        return a + b

    if __name__ == "__main__":
        srv.run()
    '''
)

GATES = {"mcp-contract", "mcp-conformance", "mcp-scenarios", "mcp-latency", "mcp-tool-poisoning"}


@pytest.fixture
def server_file(tmp_path: Path) -> Path:
    path = tmp_path / "server.py"
    path.write_text(SERVER_SOURCE, encoding="utf-8")
    return path


def command(path: Path) -> str:
    """A command line that starts the server with this interpreter, quoted for the OS."""
    return f'"{sys.executable}" "{path}"' if sys.platform == "win32" else f"{sys.executable} {path}"


def test_mcp_config_is_read_and_checked(tmp_path: Path) -> None:
    (tmp_path / "prodigyqa.toml").write_text(
        '[mcp]\nservers = "uv run server.py"\nenv = ["API_BASE"]\nignore = ["encoded-blob"]\n',
        encoding="utf-8",
    )
    config = load_config(tmp_path)
    assert config.mcp.servers == ("uv run server.py",)
    assert config.mcp.env == ("API_BASE",)
    assert config.scenario_file() is None
    (tmp_path / "mcp-scenarios.toml").write_text("", encoding="utf-8")
    assert config.scenario_file() == tmp_path / "mcp-scenarios.toml"
    (tmp_path / "prodigyqa.toml").write_text("[mcp]\nserver = 'x'\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown mcp key"):
        load_config(tmp_path)


def test_cli_checks_a_stdio_server_in_one_command(
    tmp_path: Path,
    server_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mcp-scenarios.toml").write_text(
        '[[scenario]]\ntool = "add"\narguments = { a = 2, b = 2 }\nexpect = { contains = "4" }\n',
        encoding="utf-8",
    )
    # First run: the contract is recorded, which warns but does not fail.
    assert cli.main(["check", "--mcp", command(server_file)]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert out.startswith("prodigyqa: passed with warnings")
    assert "mcp-contract" in out
    assert (tmp_path / "prodigyqa-contracts" / "calc.json").is_file()

    assert cli.main(["check", "--mcp", command(server_file), "--json"]) == cli.EXIT_OK
    run = json.loads(capsys.readouterr().out)
    assert run["verdict"] == "passed"
    names = {c["name"] for c in run["checks"]}
    assert names == {
        "mcp-contract",
        "mcp-conformance",
        "mcp-scenarios",
        "mcp-latency",
        "mcp-tool-poisoning",
    }


def test_cli_reports_a_server_that_wont_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert cli.main(["check", "--mcp", "prodigyqa-no-such-command"]) == cli.EXIT_FAILED
    out = capsys.readouterr().out
    assert "ERRORED  mcp-server" in out
    assert "Could not connect" in out


def test_cli_rejects_a_broken_scenario_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "mcp-scenarios.toml").write_text("[[scenario]]\n", encoding="utf-8")
    assert cli.main(["check", "--mcp", "anything"]) == cli.EXIT_USAGE
    assert "needs tool" in capsys.readouterr().err


def test_mcp_server_fixture_and_gates_in_pytest(
    pytester: pytest.Pytester, server_file: Path
) -> None:
    pytester.makepyfile(
        """
        def test_add(mcp_server):
            call = mcp_server.call("add", a=2, b=2)
            assert call.ok and call.structured == {"result": 4}
        """
    )
    result = pytester.runpytest(f"--qa-mcp={command(server_file)}", "--qa-report=out")
    result.assert_outcomes(passed=1)
    run = json.loads((pytester.path / "out" / "results.json").read_text())
    names = {c["name"] for c in run["checks"]}
    assert {"mcp-contract", "mcp-conformance", "mcp-tool-poisoning"} <= names


def test_mcp_server_fixture_without_a_server_says_how_to_add_one(pytester: pytest.Pytester) -> None:
    pytester.makepyfile("def test_add(mcp_server):\n    pass\n")
    result = pytester.runpytest()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*--qa-mcp TARGET*"])


def test_servers_in_the_config_run_from_its_directory(
    tmp_path: Path,
    server_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exe = sys.executable.replace("\\", "/")
    (tmp_path / "prodigyqa.toml").write_text(
        f'[mcp]\nservers = ["\\"{exe}\\" server.py"]\ncontracts = "contracts"\n',
        encoding="utf-8",
    )
    elsewhere = tmp_path / "sub"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert cli.main(["check", "--json"]) == cli.EXIT_OK
    run = json.loads(capsys.readouterr().out)
    assert {c["name"] for c in run["checks"]} == GATES
    assert (tmp_path / "contracts" / "calc.json").is_file()


def test_a_crashing_server_shows_what_it_wrote(tmp_path: Path) -> None:
    from prodigyqa.mcp import MCPConnectError, MCPSession

    crash = tmp_path / "crash.py"
    crash.write_text("import sys\nprint('missing API_TOKEN', file=sys.stderr)\nsys.exit(3)\n")
    with pytest.raises(MCPConnectError, match="The server wrote:\n  missing API_TOKEN"):
        MCPSession(command(crash)).__enter__()


def test_the_server_log_is_kept_out_of_the_terminal(
    server_file: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    from prodigyqa.mcp import MCPSession

    with MCPSession(command(server_file)) as server:
        assert not server.call("no-such-tool").ok
        server.tools()  # a round trip, so the server has logged the failed call
        assert "no-such-tool" in server.server_log()
    assert "no-such-tool" not in capfd.readouterr().err

"""What a service refuses ends every command with the same exit code
(REQ-API-CLI-18): 2, as when the running app refuses it."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from stonks.cli import app
from stonks.cli_common import ExitCode

CONFIG = """
[lake]
path = "lake.duckdb"

[state]
path = "state.sqlite"

[registry]
artifacts_dir = "artifacts"
""".strip()


@pytest.fixture
def shell(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "default.toml").write_text(CONFIG)
    runner = CliRunner()
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    return lambda line: runner.invoke(app, line.split(), env={"COLUMNS": "250"})


@pytest.mark.parametrize(
    "line",
    [
        "registry promote nope",
        "registry retire nope --reason old",
        "registry versions nope",
        "golive check nope",
        "users disable --email nobody@example.com",
        "halts clear 99 --reason done",
        "universe show nope",
        "universe update nope --name x",
        "universe delete nope --yes",
        "live stage show pf_nope",
        "lab verify nope",
        "reconcile show rec_nope",
    ],
)
def test_what_is_not_there_is_a_usage_error(shell, line):
    result = shell(line)
    assert result.exit_code == ExitCode.USAGE, result.output


def test_a_conflict_is_a_usage_error(shell):
    make = "universe create mine --tickers AAPL.US"
    assert shell(make).exit_code == ExitCode.OK
    assert shell(make).exit_code == ExitCode.USAGE

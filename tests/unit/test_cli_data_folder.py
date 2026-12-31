"""A command that changes data says on stderr which data folder it uses
(REQ-API-CLI-25)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stonks import cli, cli_data_folder
from tools.cli_parity import READS, commands


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / ("a long folder name " * 5).strip() / "data"
    monkeypatch.setenv("STONKS_DATA_DIR", str(folder))
    monkeypatch.chdir(tmp_path)
    return folder


def _run(line: str):
    return CliRunner().invoke(cli.app, line.split())


def test_a_write_names_its_data_folder_once_on_stderr(data):
    result = _run("db init")
    assert result.exit_code == 0, result.output
    assert result.stderr.splitlines().count(f"data folder: {data}") == 1
    assert "data folder:" not in result.stdout


def test_a_read_says_nothing(data):
    _run("db init")
    result = _run("tickets list --json")
    assert "data folder:" not in result.output


def test_json_of_a_write_stays_json(data):
    _run("db init")
    result = _run("tax settings --json")
    json.loads(result.stdout)
    assert f"data folder: {data}" in result.stderr


def test_a_relative_folder_is_shown_in_full(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", "mine")
    assert f"data folder: {tmp_path / 'mine'}" in _run("db init").stderr


def test_a_restore_names_the_folder_it_fills(data, tmp_path):
    result = _run(f"backup restore nope --reason test --data-dir {tmp_path / 'other'}")
    assert f"data folder: {tmp_path / 'other'}" in result.stderr
    assert "data folder:" not in _run("backup list").output


@pytest.mark.parametrize(
    ("line", "says"), [("schedule run-now nope --reason x", 1), ("schedule next", 0)]
)
def test_the_scheduler_says_it_when_it_runs_a_job(data, monkeypatch, line, says, capsys):
    monkeypatch.setattr("sys.argv", ["stonks", *line.split()])
    with pytest.raises(SystemExit):
        cli.main()
    out, err = capsys.readouterr()
    assert err.count("data folder:") == says
    assert "data folder:" not in out


def test_a_lake_kept_elsewhere_is_named_too(tmp_path):
    from stonks.config import LakeConfig, Settings, StateConfig

    settings = Settings(
        lake=LakeConfig(path=tmp_path / "big" / "lake.duckdb"),
        state=StateConfig(path=tmp_path / "small" / "state.sqlite"),
    )
    assert cli_data_folder.data_folder_line(settings) == (
        f"data folder: {tmp_path / 'small'} (lake: {tmp_path / 'big' / 'lake.duckdb'})"
    )


def test_every_command_that_changes_data_here_says_it():
    """The rule against the one table of commands (tools/cli_parity.py)."""
    tree = commands()
    said = {name for name, command in tree.items() if cli_data_folder.changes_data(name, command)}
    assert said == set(tree) - READS - cli_data_folder.NOT_HERE
    assert set(tree) >= cli_data_folder.NOT_HERE

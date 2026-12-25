"""Every command refuses a bad option value with exit code 2 and never
shows a traceback (REQ-API-CLI-2). The commands and their options come from
the real command tree, so a new command is covered without a change here."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from stonks import cli

DATES = {
    "since", "until", "start", "end", "as_of", "ends", "intraday_since", "on", "expiry",
}  # fmt: skip
JSON = {"params", "spec", "mapping", "tuner_options"}
INTERVALS = {"interval", "source_interval", "target_interval"}
BAD = (
    dict.fromkeys(DATES, "2026-13-45")
    | dict.fromkeys(JSON, "{not json")
    | dict.fromkeys(INTERVALS, "nope")
    | {"asset_class": "nope", "tickers": " , ", "underlyings": "A B"}
)
#: A good value for each required option, so that only the bad one is wrong.
GOOD = {
    "start": "2024-01-01", "end": "2024-06-01", "as_of": "2024-06-01", "tickers": "AAPL.US",
    "underlyings": "AAPL.US", "underlying": "AAPL.US", "strategy": "momentum",
    "factor": "mom_12_1", "factors": "mom_12_1", "reason": "a long enough reason",
    "kind": "deposit", "amount": "1", "condition": "crosses_above", "countries": "USA",
    "source_interval": "1h", "target_interval": "4h", "chains": "ethereum", "pairs": "EURUSD",
    "spec": "{}", "year": "2024", "side": "buy", "quantity": "1", "ticker": "AAPL.US",
}  # fmt: skip


def _leaves(command: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], Any]]:
    children = getattr(command, "commands", None)
    if children is None:
        yield path, command
        return
    for name, child in sorted(children.items()):
        yield from _leaves(child, (*path, name))


def _cases() -> list[Any]:
    out = []
    for path, command in _leaves(typer.main.get_command(cli.app)):
        for param in command.params:
            if param.name in BAD and not getattr(param, "is_flag", False):
                flag = param.opts[0]
                out.append(pytest.param(path, command, param.name, id=f"{' '.join(path)} {flag}"))
    return out


def _args(path: tuple[str, ...], command: Any, bad: str, tmp: str) -> list[str]:
    options: list[str] = []
    positional: list[str] = []
    for param in command.params:
        if param.name == bad:
            value = BAD[bad]
        elif param.required:
            value = GOOD.get(param.name, f"{tmp}/x")
        else:
            continue
        if param.opts[0].startswith("-"):
            options += [param.opts[0], value]
        else:
            positional.append(value)
    return [*path, *options, *positional]


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory) -> str:
    """One migrated data folder for every case."""
    root = tmp_path_factory.mktemp("cli")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("STONKS_DATA_DIR", str(root))
        assert CliRunner().invoke(cli.app, ["db", "init"]).exit_code == 0
    return str(root)


@pytest.fixture
def shell(data_dir, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STONKS_DATA_DIR", data_dir)
    monkeypatch.setenv("COLUMNS", "300")
    monkeypatch.setenv("EODHD_API_KEY", "test")
    monkeypatch.chdir(tmp_path)
    # the CSV an import reads, so that only the bad option is wrong
    (tmp_path / "x").write_text("date,symbol\n", encoding="utf-8")
    monkeypatch.setattr(importlib.import_module("stonks.env_secrets"), "load_env", lambda: None)


@pytest.mark.parametrize(("path", "command", "bad"), _cases())
def test_a_bad_value_is_a_usage_error(shell, tmp_path, path, command, bad):
    result = CliRunner().invoke(cli.app, _args(path, command, bad, str(tmp_path)), input="")
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    assert result.exit_code == 2, result.output
    assert "Traceback" not in result.output


def test_the_sweep_covers_the_command_tree():
    assert len(_cases()) > 100


@pytest.mark.parametrize(
    "args",
    [
        ["registry", "list", "--status", "nope"],
        ["ingest", "aggregate", "--tickers", "AAPL.US", "--from", "4h", "--to", "1h"],
        ["tick", "--tickers", ""],
        ["health", "--tickers", "AAPL US"],
    ],
    ids=["status", "finer-target", "empty-tickers", "space-in-ticker"],
)
def test_other_bad_values(shell, args):
    result = CliRunner().invoke(cli.app, args)
    assert result.exit_code == 2, result.output


def _main(monkeypatch, *argv: str) -> int:
    monkeypatch.setattr("sys.argv", ["stonks", *argv])
    with pytest.raises(SystemExit) as code:
        cli.main()
    return int(code.value.code or 0)


def test_a_file_that_cannot_be_written_is_one_sentence(shell, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "folder"
    folder.mkdir()
    assert _main(monkeypatch, "report", f"--out={folder}") == 2
    out = capsys.readouterr().err
    assert "folder" in out and "Traceback" not in out


def test_a_file_that_is_missing_is_one_sentence(shell, tmp_path, monkeypatch, capsys):
    missing = str(tmp_path / "missing.csv")
    assert _main(monkeypatch, "universe", "create", "mine", "--csv", missing) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_another_file_error_keeps_its_traceback(monkeypatch):
    def broken() -> None:
        raise PermissionError(13, "denied", "state.sqlite")

    monkeypatch.setattr(cli, "app", broken)
    monkeypatch.setattr("sys.argv", ["stonks", "health"])
    with pytest.raises(PermissionError):
        cli.main()


def test_a_reader_that_left_is_no_traceback(monkeypatch):
    closed: list[int] = []
    monkeypatch.setattr(cli.os, "open", lambda *_a: 9)
    monkeypatch.setattr(cli.os, "dup2", lambda src, _dst: closed.append(src))

    class _Out:
        def flush(self) -> None:
            raise BrokenPipeError

        def fileno(self) -> int:
            return 1

    def gone() -> None:
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr(cli, "app", gone)
    monkeypatch.setattr(cli.sys, "stdout", _Out())
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == 1
    assert closed == [9]

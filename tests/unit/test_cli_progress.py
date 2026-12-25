"""A long command shows that it lives, on stderr, and Ctrl+C says how to go
on (REQ-API-CLI-13)."""

from __future__ import annotations

import time

import pytest
import typer

from stonks import cli, cli_progress
from stonks.cli_common import ExitCode
from stonks.core.progress import step


def test_a_line_comes_at_least_every_ten_seconds():
    assert cli_progress.EVERY_SECONDS < 10


def _wait_for(capsys, words: str, seconds: float = 10.0) -> tuple[str, str]:
    out = err = ""
    end = time.monotonic() + seconds
    while words not in err and time.monotonic() < end:
        time.sleep(0.02)
        more = capsys.readouterr()
        out, err = out + more.out, err + more.err
    return out, err


def test_a_busy_command_says_so_on_stderr(capsys):
    with cli_progress.watching(["backup", "backup"], every=0.02):
        out, err = _wait_for(capsys, "still working")
    assert "backup backup: 0 s, still working" in err
    assert out == ""


def test_the_line_names_the_step_the_work_reports(capsys):
    with (
        cli_progress.watching(["--as", "a@example.com", "ingest", "prices"], every=0.02),
        step("tickers", "Tickers", total=20, unit="ticker") as tickers,
    ):
        tickers.advance(3)
        _, err = _wait_for(capsys, "3 of 20")
    assert "ingest prices: 0 s, Tickers: 3 of 20 tickers" in err


def test_a_quick_command_prints_nothing(capsys):
    with cli_progress.watching(["db", "info"]):
        pass
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("line", ["serve", "schedule run", "telegram poll", "mcp"])
def test_a_server_gets_no_lines(capsys, line):
    with cli_progress.watching(line.split(), every=0.01):
        time.sleep(0.3)
    assert capsys.readouterr().err == ""


def test_no_lines_while_a_person_is_asked(capsys):
    with cli_progress.quiet(), cli_progress.watching(["tick"], every=0.01):
        time.sleep(0.3)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("args", "name"),
    [
        (["ingest", "backfill", "run", "--budget", "10"], "ingest backfill run"),
        (["--as", "tick@example.com", "tick"], "tick"),
        (["schedule", "run-now", "ingest"], "schedule run-now"),
        (["--help"], ""),
    ],
)
def test_the_command_name_comes_from_the_command_line(args, name):
    assert cli_progress.command_name(args) == name


def test_every_note_belongs_to_a_command():
    names = cli_progress_names()
    for key in {*cli_progress.STOPPED_NOTES, *cli_progress.UNTIL_STOPPED} - {"schedule run"}:
        assert any(n == key or n.startswith(f"{key} ") for n in names), key


def cli_progress_names() -> list[str]:
    from tools.cli_parity import commands

    return list(commands())


def test_the_most_specific_note_wins():
    assert "goes on from there" in cli_progress.stopped_note("ingest backfill run")
    assert "already fetched is kept" in cli_progress.stopped_note("ingest prices")
    assert "run the same command again" in cli_progress.stopped_note("report")


def test_ctrl_c_ends_with_one_line_on_how_to_go_on(monkeypatch, capsys):
    app = typer.Typer(add_completion=False)

    @app.command()
    def tick() -> None:
        raise KeyboardInterrupt

    app.command("other")(lambda: None)
    monkeypatch.setattr(cli, "app", app)
    monkeypatch.setattr("sys.argv", ["stonks", "tick"])
    with pytest.raises(SystemExit) as code:
        cli.main()
    out, err = capsys.readouterr()
    assert code.value.code == ExitCode.INTERRUPTED
    assert out == ""
    assert "sent twice" in err and "Traceback" not in err

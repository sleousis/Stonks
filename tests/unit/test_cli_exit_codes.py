"""One table of ``stonks`` exit codes, in the code and in the docs
(REQ-API-CLI-18)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import typer

from stonks import cli
from stonks.cli_common import ExitCode
from stonks.store.lake import LakeLocked

ROOT = Path(__file__).parents[2]
DOC = ROOT / "docs" / "operations.md"


def test_the_codes_follow_the_usual_shell_meanings():
    assert ExitCode.OK == 0
    assert ExitCode.FAILED == 1
    assert ExitCode.USAGE == 2
    assert ExitCode.BUSY == 3
    assert ExitCode.INTERRUPTED == 130


def test_the_restart_code_is_the_one_the_launcher_knows():
    from stonks.autodeploy.contract import RESTART_EXIT_CODE

    assert ExitCode.RESTART == RESTART_EXIT_CODE


def _doc_table() -> dict[int, str]:
    text = DOC.read_text(encoding="utf-8")
    start = text.index("<!-- exit-codes:start -->")
    end = text.index("<!-- exit-codes:end -->")
    rows = re.findall(r"^\| `(\d+)` \| (.+?) \|", text[start:end], flags=re.M)
    return {int(code): meaning for code, meaning in rows}


def test_the_operations_guide_lists_every_code_once():
    assert sorted(_doc_table()) == sorted(int(code) for code in ExitCode)


def test_no_command_exits_with_a_code_outside_the_table():
    """A literal exit code in a command module must be one the table lists."""
    allowed = {int(code) for code in ExitCode}
    pattern = re.compile(r"(?:typer\.Exit|SystemExit)\((?:code=)?(\d+)\)")
    found: list[str] = []
    for path in sorted((ROOT / "src" / "stonks").glob("cli*.py")):
        for number in pattern.findall(path.read_text(encoding="utf-8")):
            if int(number) not in allowed:
                found.append(f"{path.name}: {number}")
    assert not found, f"exit codes missing from ExitCode: {found}"


def test_a_held_lake_exits_busy(monkeypatch):
    def run() -> None:
        raise LakeLocked(Path("lake.duckdb"))

    monkeypatch.setattr(cli, "app", run)
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == ExitCode.BUSY


def test_ctrl_c_outside_the_command_exits_130(monkeypatch, capsys):
    def run() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "app", run)
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == ExitCode.INTERRUPTED
    assert "Traceback" not in capsys.readouterr().err


def _tiny(fn) -> typer.Typer:
    app = typer.Typer(add_completion=False)
    app.command()(fn)
    app.command("other")(lambda: None)
    return app


def test_ctrl_c_inside_a_command_exits_130(monkeypatch):
    def interrupted() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "app", _tiny(interrupted))
    monkeypatch.setattr("sys.argv", ["stonks", "interrupted"])
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == ExitCode.INTERRUPTED


def test_ctrl_c_at_a_prompt_exits_130(monkeypatch):
    """Typer turns Ctrl+C at a prompt into an abort with exit 1. The entry
    point gives it the interrupted code instead."""

    def prompt() -> None:
        # What click.prompt does when Ctrl+C reaches input().
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt:
            raise typer.Abort() from None

    monkeypatch.setattr(cli, "app", _tiny(prompt))
    monkeypatch.setattr("sys.argv", ["stonks", "prompt"])
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == ExitCode.INTERRUPTED


def test_a_failed_check_keeps_exit_1(monkeypatch):
    def failed() -> None:
        raise typer.Exit(ExitCode.FAILED)

    monkeypatch.setattr(cli, "app", _tiny(failed))
    monkeypatch.setattr("sys.argv", ["stonks", "failed"])
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == ExitCode.FAILED


def test_a_usage_error_keeps_exit_2(monkeypatch):
    monkeypatch.setattr(cli, "app", _tiny(lambda: None))
    monkeypatch.setattr("sys.argv", ["stonks", "nope"])
    with pytest.raises(SystemExit) as code:
        cli.main()
    assert code.value.code == ExitCode.USAGE

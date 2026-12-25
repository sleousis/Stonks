"""No command waits for an answer nobody can give: a question without a
terminal is a usage error (REQ-API-CLI-9, REQ-API-CLI-17)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

import stonks
from stonks import cli_common
from stonks.auth import prompt

SRC = Path(stonks.__file__).parent
#: The modules that may ask. Each checks for a terminal first.
MAY_ASK = {
    "cli_common.py",
    "auth/prompt.py",
    "autodeploy/cli.py",
    "connections/__main__.py",
}
_ASKING = {"typer.prompt", "typer.confirm", "click.prompt", "click.confirm", "getpass.getpass"}


def _asks(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = [ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)]
    options = [
        kw.arg
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and ast.unparse(n.func) in ("typer.Option", "Option")
        for kw in n.keywords
    ]
    return bool(_ASKING & set(calls)) or "input" in calls or "prompt" in options


def test_only_the_guarded_helpers_ask():
    asking = {p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if _asks(p)}
    assert asking == MAY_ASK


@pytest.fixture
def nobody(monkeypatch):
    monkeypatch.setattr(cli_common, "interactive", lambda: False)

    def asked(*_a, **_k):
        raise AssertionError("asked with nobody at the terminal")

    monkeypatch.setattr(typer, "prompt", asked)
    monkeypatch.setattr(typer, "confirm", asked)


def test_a_confirmation_needs_yes_without_a_terminal(nobody):
    with pytest.raises(typer.BadParameter) as raised:
        cli_common.confirm("Write 2 tickets?", yes=False)
    assert "--yes" in raised.value.message
    cli_common.confirm("Write 2 tickets?", yes=True)


def test_a_confirmation_is_asked_at_a_terminal(monkeypatch):
    monkeypatch.setattr(cli_common, "interactive", lambda: True)
    monkeypatch.setattr(typer, "confirm", lambda _q, **_kw: True)
    cli_common.confirm("Go on?", yes=False)
    monkeypatch.setattr(typer, "confirm", lambda _q, **_kw: False)
    with pytest.raises(typer.Abort):
        cli_common.confirm("Go on?", yes=False)


def test_a_typed_phrase_needs_a_terminal(nobody):
    with pytest.raises(typer.BadParameter) as raised:
        cli_common.typed_phrase("Type GO", unchanged="nothing was placed")
    assert "nothing was placed" in raised.value.message


def test_interactive_is_false_without_stdin(monkeypatch):
    monkeypatch.setattr(cli_common.sys, "stdin", None)
    assert cli_common.interactive() is False


@pytest.mark.parametrize(
    "args",
    [
        ["users", "bootstrap", "--email", "a@example.com"],
        ["users", "reset-password", "--email", "a@example.com"],
        ["users", "create", "--email", "a@example.com", "--name", "A"],
    ],
    ids=lambda a: a[1],
)
def test_a_password_without_a_terminal_is_exit_2(tmp_path, monkeypatch, args):
    from stonks.cli import app

    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.delenv(prompt.PASSWORD_ENV, raising=False)

    def asked(*_a):
        raise AssertionError("asked for a password with nobody at the terminal")

    monkeypatch.setattr(prompt.getpass, "getpass", asked)
    runner = CliRunner()
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    result = runner.invoke(app, args)
    assert result.exit_code == 2, result.output
    assert prompt.PASSWORD_ENV in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["universe", "delete", "mine"],
        ["users", "delete", "--email", "a@example.com", "--reason", "asked"],
    ],
    ids=lambda a: a[0],
)
def test_a_delete_without_yes_is_exit_2(args):
    from stonks.cli import app

    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2
    assert "--yes" in result.output

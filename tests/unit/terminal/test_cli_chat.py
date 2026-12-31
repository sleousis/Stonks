"""``stonks chat`` and ``stonks ask`` as commands (REQ-API-CLI-20,
REQ-API-CLI-24): what they read, what they print and how they exit."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from typer.testing import CliRunner, Result

from stonks import cli, cli_chat, cli_common
from stonks.cli_common import ExitCode
from stonks.config import Settings
from tests.unit.terminal.fake_app import (
    BASE,
    CONFIRM,
    TOKEN,
    FakeApp,
    Turn,
    finished,
    said,
    step,
)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> FakeApp:
    fake = FakeApp()
    asked: list[tuple[str, str]] = []

    def connect(url: str, token: str) -> Any:
        asked.append((url, token))
        return fake.api()

    monkeypatch.setattr(cli_chat, "_connect", connect)
    monkeypatch.setattr(cli, "_settings", Settings)
    monkeypatch.setattr(cli, "_require_config", lambda: None)
    monkeypatch.setenv("STONKS_CLI_TOKEN", TOKEN)
    monkeypatch.setattr(fake, "asked", asked, raising=False)
    return fake


def stonks(*args: str, typed: bytes | str = b"") -> Result:
    return CliRunner().invoke(cli.app, list(args), input=typed)


def question(app: FakeApp) -> str:
    [message] = app.sent("POST", "/messages")
    return message["text"]


def test_the_words_are_the_question_and_the_answer_is_the_output(app: FakeApp) -> None:
    app.turns = [Turn([step("Positions"), *said("Καλά."), finished()])]
    result = stonks("ask", "Πώς", "πάει;", "--server", BASE)
    assert (result.exit_code, result.stdout) == (ExitCode.OK, "Καλά.\n")
    assert "- Positions" in result.stderr
    assert question(app) == "Πώς πάει;"
    assert app.asked == [(BASE, TOKEN)]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("args", "typed", "text"),
    [
        ((), "Τι νέα;\r\n", "Τι νέα;"),
        (("-",), "Any news?", "Any news?"),
        (("What is this?", "-"), "a\tb\x1b[2J\n", "What is this?\n\na\tb"),
    ],
)
def test_a_pipe_is_the_question(app: FakeApp, args: Any, typed: str, text: str) -> None:
    assert stonks("ask", *args, typed=typed.encode()).exit_code == ExitCode.OK
    assert question(app) == text


@pytest.mark.parametrize(
    ("args", "typed", "words"),
    [
        ((), b"  \n", "The question is empty."),
        (("-",), b"x" * 8001, "The question has 8,001 characters. 8,000 fit in one."),
        (("hi", "--chat", "cnv_1", "--read-only"), b"", "--read-only is for a new chat."),
    ],
)
def test_a_wrong_question_is_refused_before_it_is_sent(
    app: FakeApp, args: Any, typed: bytes, words: str
) -> None:
    result = stonks("ask", *args, typed=typed)
    assert (result.exit_code, result.stdout) == (ExitCode.USAGE, "")
    assert words in result.stderr
    assert app.calls == []


def test_no_question_at_a_keyboard_waits_for_nothing(
    app: FakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_chat, "is_terminal", lambda _: True)
    result = stonks("ask")
    assert result.exit_code == ExitCode.USAGE
    assert 'stonks ask "How is my portfolio?"' in result.stderr


def test_json_is_all_there_is_on_stdout(app: FakeApp) -> None:
    app.turns = [Turn([*said("I can."), CONFIRM])]
    result = stonks("ask", "--json", "Make an alert")
    assert result.exit_code == ExitCode.WAITING == 4
    assert json.loads(result.stdout)["state"] == "waiting"
    assert result.stderr == ""


def test_a_stopped_app_is_one_sentence(app: FakeApp) -> None:
    app.refuse["GET /api/assistant/status"] = httpx2.ConnectError("refused")
    result = stonks("ask", "hi")
    assert (result.exit_code, result.stdout) == (ExitCode.FAILED, "")
    assert result.stderr == f"Stonks is not running at {BASE}. Start it with `stonks serve`.\n"


@pytest.mark.parametrize("command", [("ask", "hi"), ("chat",)])
def test_a_missing_token_is_said(
    app: FakeApp, monkeypatch: pytest.MonkeyPatch, command: tuple[str, ...]
) -> None:
    monkeypatch.setattr(cli_chat, "is_terminal", lambda _: True)
    monkeypatch.setattr("stonks.terminal.prompt.open_output", lambda: None)
    monkeypatch.delenv("STONKS_CLI_TOKEN")
    monkeypatch.delenv("STONKS_API_TOKEN", raising=False)
    monkeypatch.setattr(cli_common, "client_token", lambda: None, raising=False)
    result = stonks(*command)
    assert result.exit_code == ExitCode.USAGE
    assert "the app needs your personal API token" in result.stderr


def test_a_chat_without_a_terminal_points_to_ask(app: FakeApp) -> None:
    result = stonks("chat")
    assert result.exit_code == ExitCode.USAGE
    assert "In a script or a pipe use: stonks ask" in result.stderr
    assert app.calls == []

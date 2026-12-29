"""``stonks ask`` and ``stonks chat`` against the real app over loopback
(REQ-API-CLI-19 to REQ-API-CLI-23). A scripted model, no other network."""

from __future__ import annotations

import asyncio
import io
import json
import threading
import time
from collections.abc import Iterator
from threading import Event
from typing import Any

import pytest
import uvicorn
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output.vt100 import Vt100_Output
from typer.testing import CliRunner, Result

from stonks import cli
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.cli_common import ExitCode
from stonks.logging import RotatingLogFile
from stonks.terminal.api import ChatApi
from stonks.terminal.chat import Chat
from stonks.terminal.layout import plain
from stonks.terminal.prompt import ChatPrompt
from tests.unit.assistant.chat_support import FakeBridge
from tests.unit.terminal.fake_app import until

QUESTION = {
    "prompt": "Which listing do you mean?",
    "choices": [
        {"id": "SAP.XETRA", "label": "SAP SE", "detail": "XETRA, EUR"},
        {"id": "SAP.US", "label": "SAP SE ADR", "detail": "NYSE, USD"},
    ],
}


@pytest.fixture
def bridge() -> FakeBridge:
    return FakeBridge()


@pytest.fixture
def model(app, bridge) -> FakeChatModel:
    services = app.state.services
    services.context.settings.assistant.base_url = "http://model.local/v1"
    services.context.settings.assistant.auto_titles = False
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.bridge_factory = lambda app, principal: bridge
    return fake


@pytest.fixture
def url(app, model, tmp_path, monkeypatch) -> Iterator[str]:
    """The app on a loopback port. No lifespan jobs are needed here. It logs
    to a file, as an installed one does: it shares its process with the
    command here, and stdout belongs to the command."""
    log = RotatingLogFile(tmp_path / "app.log", max_bytes=10_000_000, files=1)
    monkeypatch.setattr("stonks.logging._OUT.sink", log)
    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    end = time.monotonic() + 30
    while not server.started:
        assert thread.is_alive() and time.monotonic() < end, "the app did not start"
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(20)
    log.close()
    assert not thread.is_alive()


@pytest.fixture
def token(people) -> str:
    return people["alice"]["headers"]["Authorization"].removeprefix("Bearer ")


@pytest.fixture
def ask(url, token, settings, monkeypatch) -> Any:
    monkeypatch.setattr(cli, "_settings", lambda: settings)
    monkeypatch.setattr(cli, "_require_config", lambda: None)
    monkeypatch.setenv("STONKS_CLI_TOKEN", token)

    def run(*args: str, typed: str = "") -> Result:
        return CliRunner().invoke(cli.app, ["ask", "--server", url, *args], input=typed)

    return run


def _api[T](url: str, token: str, work: Any) -> Any:
    async def go() -> Any:
        async with ChatApi(url, token=token) as api:
            return await work(api)

    return asyncio.run(go())


def test_ask_answers_in_a_chat_the_console_shows(ask, url, token, model) -> None:
    model.turns = [
        Script(calls=(call("get_portfolio", id="p1"),)),
        Script(text="Καλά πάει.\n\n| A | B |\n|---|---|\n| 1 | 2 |"),
    ]
    result = ask("Πώς πάει;", "--json")
    assert result.exit_code == ExitCode.OK, result.output
    found = json.loads(result.stdout)
    assert found["answer"] == "Καλά πάει.\n\n| A | B |\n|---|---|\n| 1 | 2 |"
    assert len(found["steps"]) == 1

    detail = _api(url, token, lambda api: api.open(found["chat_id"]))
    said = [m["content"] for m in detail["messages"] if m["role"] == "user"]
    assert said == ["Πώς πάει;"]
    assert detail["unread"] is False

    again = ask("--chat", found["chat_id"], "-", typed="και τώρα;")
    assert again.exit_code == ExitCode.OK, again.output
    assert len(_api(url, token, lambda api: api.chats())) == 1


def test_a_change_waits_for_the_console(ask, url, token, model, bridge) -> None:
    async def with_stop_tools(api: ChatApi) -> str:
        chat = await api.create()
        await api.change(chat["id"], toolCategories=["risk"])
        return chat["id"]

    chat = _api(url, token, with_stop_tools)
    model.turns = [Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),))]
    result = ask("--chat", chat, "Stop trading")
    assert result.exit_code == ExitCode.WAITING, result.output
    assert f"{url}/assistant/{chat}" in result.stderr
    assert bridge.finished == []
    # the chat waits, so another question is not left behind in its queue
    held = ask("--chat", chat, "and now?")
    assert held.exit_code == ExitCode.FAILED
    assert "waits for you first" in held.stderr
    assert _api(url, token, lambda api: api.open(chat))["queue"]["items"] == []


@pytest.mark.parametrize("broken", ["token", "model"])
def test_a_refusal_is_one_sentence_and_leaves_no_chat(ask, url, token, app, monkeypatch, broken):
    if broken == "token":
        monkeypatch.setenv("STONKS_CLI_TOKEN", "stk_wrong_token")
    else:
        app.state.services.context.settings.assistant.base_url = ""
    result = ask("hi")
    assert result.exit_code != ExitCode.OK
    assert result.stdout == "" and len(result.stderr.strip().splitlines()) == 1, result.stderr
    assert _api(url, token, lambda api: api.chats()) == []


def test_a_conversation_from_the_first_line_to_the_last(url, token, model) -> None:
    slow, out = Event(), io.StringIO()
    model.turns = [
        Script(calls=(call("ask_user", QUESTION, id="q1"),)),
        Script(text="The ADR it is."),
        Script(text="never read", gate=slow),
        Script(text="Back again."),
    ]

    async def go() -> list[str]:
        screen = Vt100_Output(out, lambda: Size(rows=40, columns=100), term="xterm")
        with create_pipe_input() as keys:
            prompt = ChatPrompt(output=screen, input=keys)
            async with ChatApi(url, token=token) as api:
                chat = Chat(api, prompt)
                await chat.start()

                async def typing() -> None:
                    async def shown(words: str) -> None:
                        await until(lambda: words in out.getvalue(), out.getvalue)

                    keys.send_text("Buy SAP?\r")
                    await shown("Type a number")
                    keys.send_text("2\r")
                    await shown("The ADR it is.")
                    await until(lambda: not chat.running)
                    keys.send_text("Take your time\r")
                    await until(lambda: chat.running)
                    keys.send_text("queued one\r")
                    await until(lambda: any("1 message waits" in plain(r) for r in chat.rows()))
                    keys.send_text("\x03")
                    await shown("Stopped. Nothing changed.")
                    slow.set()
                    # the turn is over a moment before the message that waited is back
                    await until(lambda: prompt._text() == "queued one")
                    keys.send_text("\r")
                    await shown("Back again.")
                    await until(lambda: not chat.running)
                    keys.send_text("/quit\r")

                hands = asyncio.ensure_future(typing())
                await asyncio.wait_for(prompt.run(chat, await api.sent_before()), 60)
                await hands
                await chat.close()
                detail = await api.open(chat.id or "")
        return [m["content"] for m in detail["messages"] if m["role"] == "user"]

    assert asyncio.run(go()) == ["Buy SAP?", "Take your time", "queued one"]

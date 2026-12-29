"""What the poll loop confirms: every update Telegram sent, whether or not
the bot has something to do with it (REQ-NOTIF-TG-7)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, cast

import pytest

from stonks.store.state import SqliteState
from stonks.telegram.api import HttpTelegramApi
from stonks.telegram.bot import TelegramBot
from stonks.telegram.links import LinkStore

#: The most updates one ``getUpdates`` answers with.
BATCH = 100


class _Resp:
    status_code = 200

    def __init__(self, result: Any) -> None:
        self._result = result

    def json(self) -> dict[str, Any]:
        return {"ok": True, "result": self._result}


class BotApiServer:
    """``requests.Session`` stand-in with Telegram's rule: an offset
    confirms (drops) every earlier update, and nothing else does."""

    def __init__(self, *updates: dict[str, Any]) -> None:
        self.pending = list(updates)
        self.sent: list[str] = []

    def post(self, url: str, json: dict[str, Any], timeout: float) -> _Resp:
        if url.endswith("/sendMessage"):
            self.sent.append(json["text"])
            return _Resp({})
        offset = json.get("offset")
        if offset is not None:
            self.pending = [u for u in self.pending if u["update_id"] >= offset]
        return _Resp(self.pending[:BATCH])


class _Context:
    def __init__(self, path) -> None:
        self._path = path

    @contextmanager
    def state(self):
        with SqliteState(self._path) as state:
            yield state


class _Echo:
    def handle(self, update) -> str:
        return f"got {update.text}"


def _message(update_id: int, **content: Any) -> dict[str, Any]:
    return {"update_id": update_id, "message": {"chat": {"id": 5, "type": "private"}, **content}}


def _sticker(update_id: int) -> dict[str, Any]:
    return _message(update_id, sticker={"emoji": "x"})


@pytest.fixture
def ctx(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
    return _Context(tmp_path / "state.sqlite")


def _bot(ctx, server) -> TelegramBot:
    api = HttpTelegramApi("1:token", session=server)
    return TelegramBot(api, cast(Any, ctx), handler=cast(Any, _Echo()))


def _offset(ctx) -> int | None:
    with ctx.state() as state:
        return LinkStore(state).get_offset()


def test_an_update_without_text_is_confirmed(ctx):
    server = BotApiServer(_sticker(7))
    bot = _bot(ctx, server)
    assert bot.poll_once(0) == 0
    assert _offset(ctx) == 8
    bot.poll_once(0)
    assert server.pending == [] and server.sent == []


def test_a_command_is_answered_whatever_came_before_it(ctx):
    server = BotApiServer(*(_sticker(i) for i in range(1, BATCH + 1)), _message(101, text="/kill"))
    bot = _bot(ctx, server)
    bot.poll_once(0)
    bot.poll_once(0)
    assert server.sent == ["got /kill"]


def test_a_mixed_batch_answers_each_text_once_and_confirms_the_rest(ctx):
    server = BotApiServer(
        _message(1, text="/help"),
        _sticker(2),
        _message(3, text="/pnl"),
        {"update_id": 4, "callback_query": {"id": "1"}},
    )
    bot = _bot(ctx, server)
    assert bot.poll_once(0) == 2
    assert _offset(ctx) == 5
    bot.poll_once(0)
    assert server.sent == ["got /help", "got /pnl"] and server.pending == []


def test_an_empty_round_leaves_the_offset_alone(ctx):
    bot = _bot(ctx, BotApiServer())
    bot.poll_once(0)
    assert _offset(ctx) is None
    with ctx.state() as state:
        LinkStore(state).set_offset(9)
    bot.poll_once(0)
    assert _offset(ctx) == 9

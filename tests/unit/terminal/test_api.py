"""The client: one plain sentence per problem, and a stream that goes on
where it broke (REQ-API-CLI-19)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx2
import pytest

from stonks.app.assistant_views import MessageSend
from stonks.terminal.api import (
    MAX_MESSAGE,
    ApiError,
    ApiUnavailableError,
    ChatApi,
    frames,
    new_message_id,
)
from tests.unit.terminal.fake_app import BASE, CREATE, TOKEN, FakeApp, custom, finished, said


def run[T](work: Callable[[], Awaitable[T]]) -> T:
    async def bounded() -> T:
        return await asyncio.wait_for(work(), 10)

    return asyncio.run(bounded())


async def _bytes(*pieces: bytes) -> AsyncIterator[bytes]:
    for piece in pieces:
        yield piece


def test_a_frame_is_read_in_any_pieces() -> None:
    raw = (
        'id: 1\r\ndata: {"seq": 1, "x": "Αξία"}\r\n\r\n: note\n\ndata: {"a":\ndata: 2}\n\n'.encode()
    )

    async def read(size: int) -> list[dict[str, Any]]:
        parts = [raw[i : i + size] for i in range(0, len(raw), size)]
        return [f async for f in frames(_bytes(*parts))]

    for size in (1, 5, 1000):
        assert run(lambda size=size: read(size)) == [{"seq": 1, "x": "Αξία"}, {"a": 2}]


def test_a_broken_frame_is_skipped() -> None:
    async def read() -> list[dict[str, Any]]:
        return [f async for f in frames(_bytes(b"data: {nope\n\ndata: [1]\n\ndata: {}\n\n"))]

    assert run(read) == [{}]


def test_a_stopped_app_is_one_sentence() -> None:
    app = FakeApp()
    app.refuse["GET /api/assistant/status"] = httpx2.ConnectError("refused")
    with pytest.raises(ApiUnavailableError) as error:
        run(app.api().status)
    assert str(error.value) == f"Stonks is not running at {BASE}. Start it with `stonks serve`."


def test_a_refusal_is_the_apps_own_sentence() -> None:
    app = FakeApp()
    detail = f"The assistant is off \x1b[2J{TOKEN}"
    app.refuse[CREATE] = (503, {"detail": detail, "code": "not_configured"})
    with pytest.raises(ApiError) as error:
        run(app.api().create)
    assert str(error.value) == "The assistant is off ***"
    assert (error.value.status, error.value.code) == (503, "not_configured")


def test_a_refused_token_says_where_to_make_one() -> None:
    app = FakeApp()
    app.refuse["GET /api/assistant/status"] = (401, {"title": "Unauthorized"})
    with pytest.raises(ApiError, match="did not accept the token in STONKS_CLI_TOKEN") as error:
        run(app.api().status)
    assert f"{BASE}/profile" in str(error.value)


def test_a_page_that_is_not_stonks() -> None:
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, text="<html>"))
    api = ChatApi(BASE, token=TOKEN, transport=transport)
    with pytest.raises(ApiError, match="did not answer like Stonks does"):
        run(api.status)


def test_the_token_never_goes_over_plain_http() -> None:
    with pytest.raises(ValueError, match="plain http"):
        ChatApi("http://example.com", token=TOKEN)


def _follow(app: FakeApp, count: int, **options: Any) -> tuple[list[int], list[bool]]:
    heard: list[bool] = []

    async def read() -> list[int]:
        chat = app.chat("one")
        app.emit(chat, *said("a", "b"), custom("status", {}), finished())
        got: list[int] = []
        async for event in app.api().events(chat.id, 0, lost=heard.append, **options):
            if "seq" in event:
                got.append(event["seq"])
            if len(got) == count:
                break
        return got

    return run(read), heard


def test_the_stream_goes_on_after_the_last_event_it_saw() -> None:
    app = FakeApp()
    app.cut_after = 2
    assert _follow(app, 5) == ([1, 2, 3, 4, 5], [True, False])
    assert [c[2]["after"] for c in app.calls] == ["0", "2"]


def test_a_reset_is_the_last_event() -> None:
    app = FakeApp()

    async def read() -> list[Any]:
        chat = app.chat("one")
        app.emit(chat, custom("reset", {"reason": "deleted"}))
        return [e.get("name") async for e in app.api().events(chat.id, 0)]

    assert run(read) == ["stonks.heartbeat", "stonks.reset"]


def test_it_gives_up_after_its_patience() -> None:
    app = FakeApp()

    async def read() -> None:
        chat = app.chat("one")
        path = f"GET /api/assistant/conversations/{chat.id}/events"
        app.refuse[path] = httpx2.ConnectError("refused")
        async for _ in app.api().events(chat.id, 0, patience=0.0):
            pass

    with pytest.raises(ApiUnavailableError, match=r"connection to Stonks at .* was lost"):
        run(read)


def test_a_refused_stream_is_not_tried_again() -> None:
    app = FakeApp()

    async def read() -> None:
        async for _ in app.api().events("cnv_gone", 0):
            pass

    with pytest.raises(ApiError, match="No such chat"):
        run(read)
    assert len(app.calls) == 1


@pytest.mark.parametrize("problem", [httpx2.ReadTimeout("late"), httpx2.ReadError("cut")])
def test_a_message_whose_reply_is_lost_goes_again_with_its_own_id(problem: Exception) -> None:
    bodies: list[Any] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            raise problem
        return httpx2.Response(202, json={"turn": {"id": "trn_1"}})

    api = ChatApi(BASE, token=TOKEN, transport=httpx2.MockTransport(answer), pause=0.0)
    assert run(lambda: api.send("cnv_1", "Go", "msg_1")) == {"turn": {"id": "trn_1"}}
    assert bodies == [{"clientMessageId": "msg_1", "text": "Go"}] * 2


def test_a_refused_message_is_not_sent_again() -> None:
    app = FakeApp()
    path = "/api/assistant/conversations/cnv_1/messages"
    app.refuse[f"POST {path}"] = (409, {"detail": "At most 20 messages can wait in one chat."})
    with pytest.raises(ApiError, match="At most 20"):
        run(lambda: app.api().send("cnv_1", "Go", "msg_1"))
    assert len(app.calls) == 1


def test_the_longest_message_is_the_one_the_app_takes() -> None:
    [limit] = [m.max_length for m in MessageSend.model_fields["text"].metadata if m]
    assert limit == MAX_MESSAGE
    assert MessageSend(client_message_id=new_message_id(), text="x")

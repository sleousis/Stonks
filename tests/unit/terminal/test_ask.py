"""One question, one answer (REQ-API-CLI-20)."""

from __future__ import annotations

import asyncio
import io
import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import pytest

from stonks.cli_common import ExitCode
from stonks.terminal.api import ApiError, ApiUnavailableError
from stonks.terminal.ask import Asking, JsonSink, PageSink, PipeSink, Question, exit_code
from stonks.terminal.layout import Line, plain
from stonks.terminal.screen import PlainPane
from tests.unit.terminal.fake_app import (
    BASE,
    CONFIRM,
    CREATE,
    QUESTION,
    FakeApp,
    Turn,
    custom,
    finished,
    said,
    step,
    until,
)

DRAFT = custom(
    "suggested_order",
    {
        "draftId": "odr_1",
        "portfolioName": "Paper book",
        "stamp": "PAPER",
        "ticker": "AAPL.US",
        "side": "buy",
        "quantity": 10,
        "status": "pending",
    },
)


def run[T](work: Callable[[], Awaitable[T]]) -> T:
    async def bounded() -> T:
        return await asyncio.wait_for(work(), 10)

    return asyncio.run(bounded())


class Pipes:
    """``stonks ask`` into a pipe: stdout and stderr apart."""

    def __init__(self, app: FakeApp, text: str = "How is it?", **options: Any) -> None:
        self.app = app
        self.out, self.err = io.StringIO(), io.StringIO()
        self.live: list[str] = []
        self.sink = PipeSink(self.out, PlainPane(self.err), BASE)
        self.question = Question(text, **options)

    async def go(self) -> ExitCode:
        async with self.app.api() as api:
            return await Asking(api, self.question, self.sink, self._show, 80).run()

    def _show(self, line: Line) -> None:
        self.live.append(plain(line))


def ask(*turns: Turn, **options: Any) -> tuple[ExitCode, str, str]:
    pipes = Pipes(FakeApp(*turns), **options)
    code = run(pipes.go)
    return code, pipes.out.getvalue(), pipes.err.getvalue()


def test_a_pipe_gets_the_answer_and_nothing_else() -> None:
    body = [step("Positions", "Main book"), *said("## Αξία\n\n| A | B |\n|---|---|\n| 1 | 2 |\n")]
    code, out, err = ask(Turn([*body, *said("Done.", message=13), finished()]))
    assert code == ExitCode.OK
    assert out == "## Αξία\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\nDone.\n"
    assert "- Positions: Main book" in err


def test_a_table_the_answer_shows_is_part_of_it() -> None:
    table = {"kind": "positions", "mode": "PAPER", "fallbackMarkdown": "| A |\n|---|\n| 1 |"}
    app = FakeApp(Turn([custom("widget", table), *said("See above."), finished()]))
    pipes = Pipes(app)
    assert run(pipes.go) == ExitCode.OK
    assert pipes.out.getvalue() == "PAPER\n\n| A |\n|---|\n| 1 |\n\nSee above.\n"


def test_no_control_code_reaches_a_pipe() -> None:
    code, out, err = ask(Turn([step("News\x1b]0;x\x07"), *said("a\x1b", "[31mred"), finished()]))
    assert (code, out) == (ExitCode.OK, "ared\n")
    assert "\x1b" not in err and "\x07" not in err


@pytest.mark.parametrize("ending", ["length", "interrupted"])
def test_an_answer_that_does_not_come_is_a_failure(ending: str) -> None:
    code, _, _ = ask(Turn([*said("Half"), finished(ending)]))
    assert code == ExitCode.FAILED


@pytest.mark.parametrize(
    ("card", "words"), [(CONFIRM, "Waits for your yes"), (QUESTION, "Which listing")]
)
def test_a_card_waits_in_the_console(card: dict[str, Any], words: str) -> None:
    app = FakeApp(Turn([*said("I can do that."), card]))
    pipes = Pipes(app)
    assert run(pipes.go) == ExitCode.WAITING
    assert words in pipes.err.getvalue()
    assert f"{BASE}/assistant/cnv_1" in pipes.err.getvalue()
    assert not app.sent("POST", "/resume")


def test_an_order_is_shown_and_never_confirmed() -> None:
    app = FakeApp(Turn([DRAFT, *said("I drafted it."), finished()]))
    pipes = Pipes(app)
    assert run(pipes.go) == ExitCode.OK
    assert "PAPER" in pipes.err.getvalue()
    assert "Not placed. Decide in the console:" in pipes.err.getvalue()
    assert f"{BASE}/orders/approvals" in pipes.err.getvalue()
    assert {m for m, p, _ in app.calls if m != "GET"} == {"POST", "PUT"}
    assert [p for m, p, _ in app.calls if m == "POST"] == [
        "/api/assistant/conversations",
        "/api/assistant/conversations/cnv_1/messages",
    ]


def test_json_is_one_object_a_script_can_read() -> None:
    app = FakeApp(Turn([step("Positions"), DRAFT, *said("Fine."), CONFIRM]))
    out = io.StringIO()

    async def go() -> ExitCode:
        async with app.api() as api:
            sink = JsonSink(out)
            return await Asking(api, Question("How is it?"), sink, lambda _: None, 80).run()

    assert run(go) == ExitCode.WAITING
    found = json.loads(out.getvalue())
    assert (found["question"], found["answer"], found["state"]) == (
        "How is it?",
        "Fine.",
        "waiting",
    )
    assert found["url"] == f"{BASE}/assistant/{found['chat_id']}"
    assert found["steps"][0]["label"] == "Positions"
    assert found["suggested_orders"][0]["placed"] is False
    assert found["waiting"][0]["title"] == "Price alert"


def test_a_terminal_gets_one_page() -> None:
    app, out = FakeApp(Turn([step("Positions"), *said("It is **fine**."), CONFIRM])), io.StringIO()

    async def go() -> ExitCode:
        async with app.api() as api:
            sink = PageSink(PlainPane(out), BASE)
            return await Asking(api, Question("How?"), sink, lambda _: None, 80).run()

    run(go)
    assert out.getvalue().splitlines()[:5] == [
        "- Positions",
        "",
        "It is fine.",
        "",
        "Waits for your yes: Price alert",
    ]


def test_the_choices_go_with_the_new_chat() -> None:
    app = FakeApp()
    run(Pipes(app, model="gemma", read_only=True).go)
    assert app.sent("POST", "/conversations") == [{"model": "gemma", "researchOnly": True}]


def test_an_old_chat_goes_on_after_its_last_event() -> None:
    async def go() -> tuple[ExitCode, Pipes]:
        app = FakeApp(Turn([*said("New."), finished()]))
        chat = app.chat("Risk")
        app.emit(chat, *said("Old."), finished())
        pipes = Pipes(app, chat=chat.id)
        return await pipes.go(), pipes

    code, pipes = run(go)
    assert (code, pipes.out.getvalue()) == (ExitCode.OK, "New.\n")
    assert len(pipes.app.chats) == 1


def test_it_waits_for_the_answer_that_runs() -> None:
    async def go() -> tuple[ExitCode, Pipes]:
        gate = asyncio.Event()
        app = FakeApp(Turn([*said("First."), finished()], gate), Turn([*said("Mine."), finished()]))
        chat = app.chat("Risk")
        app.start(chat, "before", "other")
        pipes = Pipes(app, chat=chat.id)
        task = asyncio.ensure_future(pipes.go())
        await until(lambda: chat.queue)
        gate.set()
        return await task, pipes

    code, pipes = run(go)
    assert (code, pipes.out.getvalue()) == (ExitCode.OK, "Mine.\n")
    assert "Waiting for your other answer to finish" in pipes.live


def test_a_chat_that_waits_for_you_takes_no_question() -> None:
    async def go() -> FakeApp:
        app = FakeApp()
        chat = app.chat("Risk", hold="card")
        with pytest.raises(ApiError, match="waits for you first") as error:
            await Pipes(app, chat=chat.id).go()
        assert exit_code(error.value) == ExitCode.FAILED
        assert chat.queue == []
        return app

    run(go)


def test_ctrl_c_stops_the_answer_and_keeps_what_came() -> None:
    async def go() -> tuple[ExitCode, Pipes]:
        app = FakeApp(Turn([*said("Half")[:1], finished()], asyncio.Event()))
        pipes = Pipes(app)
        task = asyncio.ensure_future(pipes.go())
        await until(lambda: "Half" in pipes.out.getvalue())
        task.cancel()
        return await task, pipes

    code, pipes = run(go)
    assert code == ExitCode.INTERRUPTED
    assert len(pipes.app.sent("POST", "/stop")) == 1
    assert pipes.out.getvalue() == "Half\n"


def test_ctrl_c_before_the_app_replied_stops_the_answer_too() -> None:
    async def go() -> tuple[ExitCode, FakeApp]:
        app = FakeApp(Turn([*said("Half")[:1], finished()], asyncio.Event()))
        app.no_reply = "taken"
        task = asyncio.ensure_future(Pipes(app).go())
        await until(lambda: app.sent("POST", "/messages"))
        task.cancel()
        return await task, app

    code, app = run(go)
    assert code == ExitCode.INTERRUPTED
    assert len(app.sent("POST", "/stop")) == 1
    assert all(c.running is None for c in app.chats.values())


def test_ctrl_c_before_the_app_got_the_question_leaves_no_empty_chat() -> None:
    async def go() -> tuple[ExitCode, Pipes]:
        pipes = Pipes(FakeApp())
        pipes.app.no_reply = "lost"
        task = asyncio.ensure_future(pipes.go())
        await until(lambda: pipes.app.sent("POST", "/messages"))
        task.cancel()
        return await task, pipes

    code, pipes = run(go)
    assert code == ExitCode.INTERRUPTED
    assert pipes.app.chats == {}
    assert "Stopped." in pipes.err.getvalue()


def test_ctrl_c_never_stops_an_answer_that_is_not_its_own() -> None:
    async def go() -> tuple[ExitCode, FakeApp]:
        app = FakeApp(Turn(gate=asyncio.Event()))
        chat = app.chat("Risk")
        app.start(chat, "before", "other")
        await until(lambda: len(chat.log) > 2)
        app.no_reply = "taken"
        task = asyncio.ensure_future(Pipes(app, chat=chat.id).go())
        await until(lambda: chat.queue)
        task.cancel()
        return await task, app

    code, app = run(go)
    assert code == ExitCode.INTERRUPTED
    assert not app.sent("POST", "/stop")
    [chat] = app.chats.values()
    assert chat.running is not None and chat.queue == []


def test_a_refused_question_leaves_no_empty_chat() -> None:
    app = FakeApp()
    app.refuse["POST /api/assistant/conversations/cnv_1/messages"] = (422, {"detail": "Too odd."})
    with pytest.raises(ApiError, match="Too odd") as error:
        run(Pipes(app).go)
    assert exit_code(error.value) == ExitCode.USAGE
    assert app.chats == {}


def test_a_stopped_app_and_a_missing_model_are_said() -> None:
    app = FakeApp()
    app.refuse["GET /api/assistant/status"] = httpx2.ConnectError("no")
    with pytest.raises(ApiUnavailableError, match="Stonks is not running") as error:
        run(Pipes(app).go)
    assert exit_code(error.value) == ExitCode.FAILED
    app = FakeApp()
    app.refuse["GET /api/assistant/status"] = (200, {"configured": False})
    with pytest.raises(ApiError, match="no model server"):
        run(Pipes(app).go)
    assert not app.sent("POST", CREATE.split()[1])


def test_a_chat_deleted_under_the_question_is_said() -> None:
    async def go() -> None:
        app = FakeApp(Turn([*said("Half")[:1], finished()], asyncio.Event()))
        pipes = Pipes(app)
        task = asyncio.ensure_future(pipes.go())
        await until(lambda: "Half" in pipes.out.getvalue())
        app.emit(app.chats["cnv_1"], custom("reset", {"reason": "deleted"}))
        with pytest.raises(ApiError, match="This chat was deleted"):
            await task

    run(go)


def test_a_cut_connection_loses_nothing() -> None:
    app = FakeApp(Turn([*said("One ", "two ", "three"), finished()]))
    app.cut_after = 5
    pipes = Pipes(app)
    assert run(pipes.go) == ExitCode.OK
    assert pipes.out.getvalue() == "One two three\n"

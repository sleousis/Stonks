"""Every turn ends with an answer (CHAT-FAIL-1, CHAT-FAIL-34, CHAT-FAIL-35):
time and room are kept for a last answer, and a wait on a job runs in short
steps. Fake models and a fake bridge, no network. A shared fake clock moves
the turn's time, so only three tests really wait."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelChunk,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCallDelta,
    ToolSpec,
)
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome

from .chat_support import OWNER, FakeBridge, Harness, harness, run

WAIT = {
    "type": "object",
    "properties": {
        "job_id": {"type": "string"},
        "timeout_seconds": {"type": "number", "exclusiveMinimum": 0},
    },
    "required": ["job_id"],
}
JOB = {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}


class Clock:
    """The turn's clock: it moves only when a model or a tool says so."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class JobBridge(FakeBridge):
    """``wait_for_job`` and ``get_job`` over one job that ends after ``runs``
    seconds of waiting, answering as the real tools do. With a ``clock`` the
    waits only move it; without one they really sleep."""

    def __init__(self, runs: float, *, clock: Clock | None = None, read_seconds: float = 0) -> None:
        super().__init__()
        self.runs = runs
        self.waited = 0.0
        self.clock = clock
        self.read_seconds = read_seconds

    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("wait_for_job", "wait for a job", WAIT, True, False, False),
            ToolInfo("get_job", "read a job", JOB, True, False, False),
        ]

    def job(self) -> dict[str, Any]:
        ended = self.waited >= self.runs
        return {
            "id": "j1",
            "kind": "backtest",
            "status": "succeeded" if ended else "running",
            "progress": min(1.0, round(self.waited / self.runs, 2)),
        }

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        if name == "get_job":
            self.calls.append((name, dict(arguments)))
            return ToolOutcome(ok=True, content=self.job())
        if name != "wait_for_job":
            if self.clock is not None:
                self.clock.now += self.read_seconds
            return await super().call(name, arguments, progress)
        self.calls.append((name, dict(arguments)))
        pause = min(float(arguments.get("timeout_seconds", 120.0)), self.runs - self.waited)
        if self.clock is None:
            await anyio.sleep(pause)
        else:
            self.clock.now += pause
        self.waited += pause
        if progress is not None:
            progress({"jobId": "j1", "pct": round(100 * self.waited / self.runs)})
        job = self.job()
        ended = job["status"] == "succeeded"
        return ToolOutcome(
            ok=True,
            content={
                "timed_out": not ended,
                "job": job,
                "result": {"cagr": 0.1} if ended else None,
            },
        )


Step = Callable[[int, list[ChatMessage]], Sequence[Any]]


@dataclass
class ClockModel(ChatModel):
    """``working`` scripts each call that has tools, ``closing`` the last one
    without any. A float in a script moves the clock, ``("sleep", s)`` waits."""

    clock: Clock
    working: Step
    closing: Sequence[Any] = ("All I found.", ModelTurn("All I found.", finish_reason="stop"))
    name: str = "clock"
    #: ``(messages, tool names, thinking)`` of every call.
    requests: list[tuple[list[ChatMessage], list[str], bool]] = field(
        default_factory=list[tuple[list[ChatMessage], list[str], bool]]
    )

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        self.requests.append((list(messages), [t.name for t in tools], think))
        script = self.working(len(self.requests), list(messages)) if tools else self.closing
        for step in script:
            if isinstance(step, float):
                self.clock.now += step
            elif isinstance(step, tuple):
                await anyio.sleep(step[1])
            elif isinstance(step, BaseException):
                raise step
            else:
                yield step


def _reads(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
    """Every call asks for one more read, so the turn never ends by itself."""
    return [ModelTurn("", tool_calls=(call("get_bars", {"ticker": f"T{n}"}, id=f"c{n}"),))]


def _go(h: Harness, cid: str, text: str = "look", **start: Any) -> str:
    async def go() -> str:
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, **start)
            await h.runtime.wait(tid, 20)
            return tid

    return run(go)


def _last(h: Harness, cid: str) -> dict[str, Any]:
    return next(w for w in reversed(h.wire(cid)) if w["type"] in ("RUN_FINISHED", "RUN_ERROR"))


def _answer(h: Harness, cid: str) -> Any:
    conv = h.store.conversation(cid)
    assert conv is not None and conv.active_leaf_id is not None
    leaf = h.store.message(conv.active_leaf_id)
    assert leaf is not None and leaf.role == "assistant"
    return leaf


def _tool_rows(h: Harness, cid: str) -> list[dict[str, Any]]:
    return [json.loads(m.content) for m in h.store.all_messages(cid) if m.role == "tool"]


def _statuses(h: Harness, cid: str) -> dict[str, str]:
    """The last status the console heard for each call."""
    metas = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.tool_meta"]
    return {m["toolCallId"]: m["status"] for m in metas}


# ---- CHAT-FAIL-34: waiting for a job -------------------------------------------------------


def test_a_job_longer_than_the_tool_limit_is_waited_for(tmp_path):
    """The fault: one wait of up to 120 s inside a tool limit of 30 s."""
    model = FakeChatModel(
        turns=[Script(calls=(call("wait_for_job", {"job_id": "j1"}),)), Script("It made 10%.")]
    )
    bridge = JobBridge(runs=3.0)
    h = harness(tmp_path, model, bridge=bridge, tool_timeout_seconds=2.0)
    cid = h.conversation()
    _go(h, cid)
    (row,) = _tool_rows(h, cid)
    assert row["ok"] is True, row
    assert row["result"]["job"]["status"] == "succeeded"
    assert row["result"]["result"] == {"cagr": 0.1}
    # short steps, each well inside the limit of one tool call
    assert len(bridge.calls) >= 3
    assert all(args["timeout_seconds"] <= 1.0 for _name, args in bridge.calls)
    assert _last(h, cid)["result"]["ending"] == "answered"
    # the person saw it move
    pcts = [w["value"]["pct"] for w in h.wire(cid) if w.get("name") == "stonks.tool_progress"]
    assert pcts and pcts[-1] >= 33


def test_waiting_again_for_a_job_that_still_runs_is_not_a_loop(tmp_path):
    clock = Clock()
    again = Script(calls=(call("wait_for_job", {"job_id": "j1", "timeout_seconds": 20}),))
    model = FakeChatModel(turns=[again, again, again, again, Script("It made 10%.")])
    bridge = JobBridge(runs=75.0, clock=clock)
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()
    _go(h, cid)
    rows = _tool_rows(h, cid)
    assert [r["result"]["timed_out"] for r in rows] == [True, True, True, False]
    assert "not finished yet" in rows[0]["hint"] and "27% done" in rows[0]["hint"]
    assert "hint" not in rows[-1]
    assert _last(h, cid)["result"]["ending"] == "answered"


def test_checking_a_job_that_still_runs_is_not_a_loop(tmp_path):
    check = Script(calls=(call("get_job", {"job_id": "j1"}),))
    model = FakeChatModel(turns=[check, check, check, check, Script("Still running.")])
    h = harness(tmp_path, model, bridge=JobBridge(runs=60.0, clock=Clock()))
    cid = h.conversation(categories=["lab"])
    _go(h, cid)
    assert len(h.bridge.calls) == 4
    assert _last(h, cid)["result"]["ending"] == "answered"


def test_waiting_three_times_for_a_finished_job_is_still_a_loop(tmp_path):
    again = Script(calls=(call("wait_for_job", {"job_id": "j1"}),))
    model = FakeChatModel(turns=[again, again, again, Script("It made 10%.")])
    h = harness(tmp_path, model, bridge=JobBridge(runs=1.0, clock=Clock()))
    cid = h.conversation()
    _go(h, cid)
    assert _last(h, cid)["result"]["ending"] == "loop_detected"
    assert _answer(h, cid).content == "It made 10%."


def test_a_wait_stops_early_enough_for_the_last_answer(tmp_path):
    clock = Clock()

    def waits(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        ask = {"job_id": "j1", "timeout_seconds": 600}
        return [ModelTurn("", tool_calls=(call("wait_for_job", ask, id=f"c{n}"),))]

    model = ClockModel(clock, waits)
    h = harness(tmp_path, model, bridge=JobBridge(runs=900.0, clock=clock), clock=clock)
    cid = h.conversation()
    tid = _go(h, cid)
    (row,) = _tool_rows(h, cid)
    assert row["result"]["timed_out"] is True
    assert clock.now == 1000 + 240  # 300 s for the turn, 60 of them for the answer
    assert _last(h, cid)["result"]["ending"] == "deadline"
    assert h.store.turn(tid).status == "done"
    assert _answer(h, cid).content == "All I found."
    # the model is told what is still open
    assert "the backtest (still running" in model.requests[-1][0][-1].content


@pytest.mark.parametrize("why", ["a restart", "a message sent with send now"])
def test_a_wait_gives_way(tmp_path, why):
    """A person's new message, or a restart, never waits out a long job."""
    clock = Clock()
    model = FakeChatModel(
        turns=[Script(calls=(call("wait_for_job", {"job_id": "j1"}),)), Script("Later.")]
    )
    bridge = JobBridge(runs=900.0, clock=clock)
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            running = h.runtime._running[tid]
            original = bridge.call

            async def called(name: str, arguments: dict[str, Any], progress: Any = None) -> Any:
                if why == "a restart":
                    h.runtime.begin_drain(0)
                else:
                    running.steer_requested = True
                return await original(name, arguments, progress)

            bridge.call = called  # type: ignore[method-assign]
            await h.runtime.wait(tid)

    run(go)
    assert len([c for c in bridge.calls if c[0] == "wait_for_job"]) == 1
    ending = _last(h, cid)["result"]["ending"]
    assert ending == ("paused_update" if why == "a restart" else "answered")


# ---- CHAT-FAIL-1: time kept for a last answer ------------------------------------------------


def test_a_turn_out_of_time_answers_with_what_it_found(tmp_path):
    clock = Clock()
    model = ClockModel(clock, _reads)
    bridge = JobBridge(runs=1, clock=clock, read_seconds=50)
    h = harness(tmp_path, model, bridge=bridge, clock=clock, max_steps=50)
    cid = h.conversation()
    tid = _go(h, cid, "look at T0 T1 T2 T3 T4 T5 T6")
    last = _last(h, cid)
    assert last["type"] == "RUN_FINISHED", last
    assert last["result"]["ending"] == "deadline"
    assert _answer(h, cid).content == "All I found."
    assert _answer(h, cid).status == "complete"
    assert len(bridge.calls) == 5  # 250 s of reads, none starts after 240 s
    messages, tools, _think = model.requests[-1]
    assert tools == [] and "time" in messages[-1].content
    turn = h.store.turn(tid)
    assert (turn.status, turn.outcome, turn.error_code) == ("done", "deadline", None)


def test_calls_the_turn_has_no_time_for_are_not_run_and_named(tmp_path):
    clock = Clock()

    def two(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        calls = (
            call("get_bars", {"ticker": "A"}, id="a"),
            call("get_portfolio", {"ticker": "B"}, id="b"),
        )
        return [ModelTurn("", tool_calls=calls)]

    model = ClockModel(clock, two)
    bridge = JobBridge(runs=1, clock=clock, read_seconds=250)
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()
    _go(h, cid, "look at $A $B")
    assert [name for name, _ in bridge.calls] == ["get_bars"]
    assert _statuses(h, cid) == {"a": "done", "b": "not_run"}
    assert "ran out" in _tool_rows(h, cid)[1]["error"]
    assert "Read your portfolio" in model.requests[-1][0][-1].content
    row = _tool_rows(h, cid)[1]
    assert "never present the rest as complete" in row["hint"]
    assert _last(h, cid)["result"]["ending"] == "deadline"


def test_a_slow_read_stops_when_the_time_for_work_does(tmp_path):
    """240 s of the turn are for work: a read asked for near the end gets
    what is left, and its error names the time in a readable way."""
    clock = Clock()

    def late(n: int, messages: list[ChatMessage]) -> Sequence[Any]:
        return [ReasoningDelta("hm "), 239.2188, *_reads(n, messages)]

    model = ClockModel(clock, late)
    h = harness(tmp_path, model, bridge=FakeBridge(delay=5), clock=clock)
    cid = h.conversation()
    _go(h, cid, "look at T0 T1 T2 T3 T4 T5 T6")
    assert _statuses(h, cid)["c1"] == "timed_out"
    assert _tool_rows(h, cid)[0]["error"] == "The tool did not answer within 0.8 s."


def test_a_message_sent_when_the_time_is_over_waits_for_its_own_turn(tmp_path):
    """The last answer has no tools, so a new question must not end up in it."""
    clock = Clock()
    model = ClockModel(clock, _reads)
    bridge = JobBridge(runs=1, clock=clock, read_seconds=250)
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at T0 T1 T2 T3 T4 T5 T6")
            original = bridge.call

            async def called(name: str, arguments: dict[str, Any], progress: Any = None) -> Any:
                h.store.enqueue(cid, OWNER, "c-late-0001", "and also this", [], [], None)
                assert h.runtime.steer(tid) == "step"
                return await original(name, arguments, progress)

            bridge.call = called  # type: ignore[method-assign]
            await h.runtime.wait(tid, 20)

    run(go)
    assert _last(h, cid)["result"]["ending"] == "deadline"
    assert [q.text for q in h.store.queued(cid)] == ["and also this"]
    assert all("and also this" not in m.content for m in model.requests[-1][0])


def test_a_model_that_only_thinks_still_answers(tmp_path):
    clock = Clock()

    def thinks(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        return [x for _ in range(40) for x in (ReasoningDelta("hm "), 10.0)]

    model = ClockModel(clock, thinks)
    h = harness(tmp_path, model, clock=clock)
    cid = h.conversation()
    _go(h, cid)
    assert _last(h, cid)["result"]["ending"] == "deadline"
    assert _answer(h, cid).content == "All I found."
    # the last answer does not think, so its time and tokens go to the text
    assert model.requests[-1][1:] == ([], False)


def test_an_answer_being_written_may_use_the_kept_time(tmp_path):
    clock = Clock()
    text = "one two three four five six"

    def writes(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        words = [f"{w} " for w in text.split()]
        return [*[x for w in words for x in (w, 45.0)], ModelTurn(text, finish_reason="stop")]

    model = ClockModel(clock, writes)
    h = harness(tmp_path, model, clock=clock)
    cid = h.conversation()
    _go(h, cid)
    assert clock.now == 1000 + 270  # past the 240 s for work, inside the 300 s
    assert _last(h, cid)["result"]["ending"] == "answered"
    assert _answer(h, cid).content.strip() == text
    assert len(model.requests) == 1


def test_an_answer_cut_by_the_deadline_is_kept_and_is_no_error(tmp_path):
    clock = Clock()

    def writes(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        return [x for i in range(100) for x in (f"w{i} ", 10.0)]

    model = ClockModel(clock, writes)
    h = harness(tmp_path, model, clock=clock)
    cid = h.conversation()
    _go(h, cid)
    last = _last(h, cid)
    assert last["type"] == "RUN_FINISHED" and last["result"]["ending"] == "deadline"
    answer = _answer(h, cid)
    assert answer.content.startswith("w0 w1 ") and answer.status == "cut_off"
    assert len(model.requests) == 1


def test_a_call_the_deadline_cut_in_the_stream_does_not_stay_running(tmp_path):
    clock = Clock()

    def names_a_call(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        cut = [ToolCallDelta("c1", "get_bars"), 280.0, ReasoningDelta("still at it")]
        return ["Let me look. ", 10.0, *cut]

    model = ClockModel(clock, names_a_call)
    h = harness(tmp_path, model, clock=clock)
    cid = h.conversation()
    _go(h, cid)
    assert _statuses(h, cid) == {"c1": "not_run"}
    assert _last(h, cid)["result"]["ending"] == "deadline"
    assert _answer(h, cid).content == "All I found."


def test_the_clock_starts_without_a_streamed_token(tmp_path):
    """An OpenAI style server sends a tool call only with the done line: the
    turn's clock must not wait for the first text."""
    clock = Clock()
    model = ClockModel(clock, _reads)
    bridge = JobBridge(runs=1, clock=clock, read_seconds=400)
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()
    _go(h, cid, "look at T0 T1 T2 T3 T4 T5 T6")
    assert len(bridge.calls) == 1
    assert _last(h, cid)["result"]["ending"] == "deadline"


@pytest.mark.parametrize("failure", [ModelError("dropped"), ("sleep", 30)])
def test_without_a_last_answer_from_the_model_the_code_writes_it(tmp_path, failure):
    """The model hangs or fails on its last call: the person still reads what
    ran and what is missing, and the turn still ends within its deadline."""

    def step(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        if n == 1:
            return [ModelTurn("", tool_calls=(call("get_bars", {"ticker": "A"}, id="a"),))]
        ask = {"job_id": "j1", "timeout_seconds": 600}
        return [ModelTurn("", tool_calls=(call("wait_for_job", ask, id=f"w{n}"),))]

    model = ClockModel(Clock(), step, closing=[failure])
    # real time: a third is kept for the answer, and a busy machine needs the rest
    h = harness(tmp_path, model, bridge=JobBridge(runs=900.0), turn_deadline_seconds=6)
    cid = h.conversation()

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at $A")
            with anyio.fail_after(15):
                await h.runtime.wait(tid, 15)

    run(go)
    assert _last(h, cid)["result"]["ending"] == "deadline"
    text = _answer(h, cid).content
    # without the check's event the page would say "Checking figures" and then "Unverified"
    assert [w for w in h.wire(cid) if w.get("name") == "stonks.grounding"]
    assert "Read prices" in text and "the backtest (still running" in text
    assert "Jobs page" in text


def test_a_loop_whose_summary_fails_still_says_what_ran(tmp_path):
    same = Script(calls=(call("get_portfolio", {"ticker": "A"}),))
    model = FakeChatModel(turns=[same, same, same, Script(error="server busy")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "look at $A")
    assert _last(h, cid)["result"]["ending"] == "loop_detected"
    assert "Read your portfolio" in _answer(h, cid).content


def test_a_greek_question_ends_with_a_greek_answer_from_the_code(tmp_path):
    same = Script(calls=(call("get_portfolio", {"ticker": "A"}),))
    model = FakeChatModel(turns=[same, same, same, Script(error="server busy")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, "Πώς πάει το χαρτοφυλάκιό μου;")
    assert _answer(h, cid).content.startswith("Το μοντέλο δεν έγραψε απάντηση.")


def test_the_last_answer_passes_the_claim_check(tmp_path):
    """An answer written at the deadline is held to the same honesty rules."""
    clock = Clock()
    claim = "I have started a backtest for you."
    model = ClockModel(clock, _reads, closing=[claim, ModelTurn(claim, finish_reason="stop")])
    bridge = JobBridge(runs=1, clock=clock, read_seconds=250)
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()
    _go(h, cid, "look at T0 T1 T2 T3 T4 T5 T6")
    assert "Nothing was started" in _answer(h, cid).content


def test_keep_going_tells_the_model_to_finish_what_was_open(tmp_path):
    model = FakeChatModel(turns=[Script("The rest.")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    _go(h, cid, kind="keep_going", extra={"extra_steps": 8})
    last = model.requests[-1][0][-1]
    assert last.role == "user" and "still open" in last.content


def test_keep_going_after_the_time_ran_out_keeps_the_lock_on_changes(tmp_path):
    """CHAT-SAFE-5: a turn that read news makes no change by itself. Keep
    going continues that turn, so it must not lift the lock."""

    class NewsBridge(JobBridge):
        async def tools(self) -> list[ToolInfo]:
            return [*await super().tools(), ToolInfo("get_news", "news", JOB, True, False, False)]

    clock = Clock()

    def step(n: int, _messages: list[ChatMessage]) -> Sequence[Any]:
        if n == 1:
            return [ModelTurn("", tool_calls=(call("get_news", {"job_id": "x"}, id="news"),))]
        alert = {"ticker": "AAPL.US", "above": 200}
        return [ModelTurn("", tool_calls=(call("create_price_alert", alert, id=f"w{n}"),))]

    bridge = NewsBridge(runs=1, clock=clock, read_seconds=250)
    h = harness(tmp_path, ClockModel(clock, step), bridge=bridge, clock=clock, max_steps=2)
    cid = h.conversation(categories=["calendars"])
    h.store.allow_tool(cid, "create_price_alert")
    turn = h.store.turn(_go(h, cid))
    assert turn.outcome == "deadline" and [n for n, _ in bridge.calls] == ["get_news"]
    carried = turn.extra["flags"].get("carried")
    _go(h, cid, kind="keep_going", extra={"extra_steps": 2, "carried": carried})
    assert [n for n, _ in bridge.calls] == ["get_news"]  # the alert was not made


# ---- CHAT-FAIL-35: room kept for a last answer --------------------------------------------------


def test_a_turn_whose_results_fill_the_context_goes_on(tmp_path):
    """Results past the context used to end the turn in an error. The oldest
    ones become short notes instead."""
    model = FakeChatModel(
        turns=[
            *[Script(calls=(call("get_bars", {"ticker": f"T{i}"}, id=f"c{i}"),)) for i in range(5)],
            Script("Read all five."),
        ]
    )
    bridge = FakeBridge()
    bridge.content["get_bars"] = {"note": "x" * 7000}
    # the prompt may take 9.8k: 3k for the instructions and tools, about 2k a result
    h = harness(tmp_path, model, bridge=bridge, num_ctx=12288, max_tokens=1024)
    cid = h.conversation()
    _go(h, cid, "look at T0 T1 T2 T3 T4 T5 T6")
    last = _last(h, cid)
    assert last["type"] == "RUN_FINISHED", last
    assert _answer(h, cid).content == "Read all five."
    sent = [m.content for m in model.requests[-1][0] if m.role == "tool"]
    assert len(sent) == 5
    assert "left out to make room" in sent[0] and len(sent[0]) < 700
    assert "left out" not in sent[-1] and len(sent[-1]) > 7000  # the newest is whole
    assert all(s.startswith("<tool_result") and s.endswith("</tool_result>") for s in sent)

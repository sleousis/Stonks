"""The whole record of a chat turn, scene by scene.

Each scene plays one kind of turn (a plain answer, a card, a stop, a limit)
and writes down everything it left behind: the event log, the stored rows,
the audit, the turn row, what the model was sent and which tools ran. The
record must match the stored file, so a change to how the loop is built
cannot change what a turn does.

After a change of behaviour that is meant, write the files again with
``STONKS_UPDATE_GOLDEN=1`` and read the difference before a commit.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from structlog.testing import capture_logs

from stonks.assistant.compute import COMPUTE_TOOL
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.guard import Gate
from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolCallDelta,
)
from stonks.assistant.prompt import chat_system_prompt
from stonks.assistant.runtime.runner import TurnPlan
from stonks.assistant.tools import Progress, ToolInfo, ToolOutcome

from .chat_support import OWNER, FakeBridge, Harness, StreamModel, harness, run, until
from .test_chat_questions import TWO_BOOKS, AskBridge, _play
from .test_chat_safe_rows import SafeBridge, _draft
from .test_turn_endings import Clock, ClockModel, JobBridge, _reads

RECORDS = Path(__file__).parent / "turn_records"
#: Values that are times of the machine, never of the turn.
MACHINE_TIMES = {"timestamp", "startedAt", "createdAt", "expiresAt", "ttft_ms"}
#: Lines of the tool lists, some written once a process by whichever scene comes first.
TOOL_LIST_LINES = {"assistant.tool_index_built", "assistant.summary_failed"}
IDS = re.compile(r"\b(?:cnv|trn|int|aq)_[0-9a-f]{16}\b")


# ---- the record --------------------------------------------------------------------------


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "*" if k in MACHINE_TIMES else _clean(v) for k, v in value.items() if k != "seq"}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


def _event(wire: dict[str, Any]) -> dict[str, Any]:
    if wire.get("name") == "stonks.grounding":
        # the figure check has its own tests: here only that it ran, on what
        v = wire["value"]
        return {
            "type": "CUSTOM",
            "name": wire["name"],
            "messageId": v.get("messageId"),
            "status": v.get("status"),
            "notChecked": v.get("notChecked"),
        }
    if wire.get("name") == "stonks.widget":
        v = wire["value"]
        return {"type": "CUSTOM", "name": wire["name"], "keys": sorted(v)}
    return wire


def _wire(h: Harness, cid: str) -> list[dict[str, Any]]:
    """The event log. Deltas are stored in pieces that follow the machine's
    speed, so neighbours are joined."""
    out: list[dict[str, Any]] = []
    for w in h.wire(cid):
        last = out[-1] if out else None
        if last is not None and w["type"].endswith("_CONTENT") and last["type"] == w["type"]:
            last["delta"] += w["delta"]
        else:
            out.append(dict(_event(w)))
    return out


def _sent(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    base = chat_system_prompt("").rstrip("\n")
    return [
        {
            "role": m.role,
            "content": m.content.replace(base, "<prompt>"),
            **(
                {"calls": [[c.id, c.name, c.arguments] for c in m.tool_calls]}
                if m.tool_calls
                else {}
            ),
            **({"answers": m.tool_call_id} if m.tool_call_id else {}),
        }
        for m in messages
    ]


def record(h: Harness, cid: str, logged: list[str]) -> str:
    """Everything the scene left behind, one JSON value per line."""
    lines: list[tuple[str, Any]] = [("event", w) for w in _wire(h, cid)]
    for m in h.store.all_messages(cid):
        meta = {k: sorted(v) if k == "grounding" else v for k, v in m.meta.items()}
        meta.pop("widgets", None)
        lines.append(
            (
                "message",
                {
                    "id": m.id,
                    "parent": m.parent_id,
                    "role": m.role,
                    "content": m.content,
                    "status": m.status,
                    "turn": m.turn_id,
                    "calls": [[c.id, c.name, c.arguments] for c in m.tool_calls],
                    "answers": m.tool_call_id,
                    "reasoning": m.reasoning,
                    "reasoning_ms": m.reasoning_ms,
                    "meta": meta,
                },
            )
        )
    turns = h.store.turns_of(cid)
    for t in turns:
        extra = {k: v for k, v in t.extra.items() if k in ("flags", "metrics", "trace")}
        lines.append(("turn", {"id": t.id, "status": t.status, "outcome": t.outcome, **extra}))
    keep = ("tool_call_id", "tool", "arguments_sha256", "status", "duration_ms", "write")
    keep += ("across_users", "change_summary", "injection_flag")
    for row in h.store.audit_rows(turn_ids=[t.id for t in turns]):
        lines.append(("audit", {k: row[k] for k in keep}))
    for card in h.store.open_interrupts(cid):
        lines.append(("open_card", {"call": card.tool_call_id, "payload": card.payload}))
    conv = h.store.conversation(cid)
    assert conv is not None
    lines.append(
        (
            "chat",
            {"hold": conv.queue_hold, "tools": conv.tool_categories, "leaf": conv.active_leaf_id},
        )
    )
    lines += [("tool_ran", [name, args]) for name, args in h.bridge.calls]
    for request in getattr(h.model_box[0], "requests", []):
        messages, names = request[:2] if isinstance(request, tuple) else (request, None)
        lines.append(("model_was_sent", _sent(messages)))
        if names is not None:
            lines.append(("tools_offered", sorted(names)))
    lines += [("logged", name) for name in logged]
    text = "\n".join(
        f"{kind} {json.dumps(_clean(v), sort_keys=True, ensure_ascii=False, default=str)}"
        for kind, v in lines
    )
    names: dict[str, str] = {}

    def short(found: re.Match[str]) -> str:
        return names.setdefault(found[0], f"{found[0][:3]}#{len(names) + 1}")

    return IDS.sub(short, text) + "\n"


# ---- the scenes ----------------------------------------------------------------------------

Scene = Callable[[Path], tuple[Harness, str]]
SCENES: dict[str, Scene] = {}


def scene(fn: Scene) -> Scene:
    SCENES[fn.__name__.strip("_")] = fn
    return fn


def _turn(text: str = "", *calls: ToolCall, **kw: Any) -> ModelTurn:
    kw.setdefault("finish_reason", "tool_calls" if calls else "stop")
    return ModelTurn(text=text, tool_calls=calls, **kw)


def _set(
    tmp: Path, model: ChatModel, *, tools: tuple[str, ...] = (), allow: str = "", **kw: Any
) -> tuple[Harness, str]:
    """A chat with these tool categories. ``allow`` is a tool the person
    said "don't ask again" for."""
    kw.setdefault("clock", Clock())
    h = harness(tmp, model, **kw)
    cid = h.conversation(categories=tools)
    if allow:
        h.store.allow_tool(cid, allow)
    return h, cid


def _once(h: Harness, cid: str, text: str = "look", **start: Any) -> str:
    async def go() -> str:
        async with h.runtime.serve():
            tid, _ = h.start(cid, text, **start)
            await h.runtime.wait(tid)
            return tid

    return run(go)


def _then(h: Harness, cid: str, kind: str, **extra: Any) -> None:
    """A second run that goes on from the first."""

    async def go() -> None:
        conv = h.store.conversation(cid)
        assert conv is not None
        first = h.store.turns_of(cid)[-1]
        tid = h.store.start_turn(
            cid,
            OWNER,
            kind=kind,
            user_message_id=None,
            model="f",
            prompt_version="t",
            thinking=False,
            parent_turn_id=first.id,
        )
        plan = TurnPlan(
            cid, OWNER, tid, kind, None, conv.active_leaf_id, parent_turn_id=first.id, extra=extra
        )
        async with h.runtime.serve():
            h.runtime.launch(plan)
            await h.runtime.wait(tid)

    run(go)


def _decide(h: Harness, cid: str, decision: str, **more: Any) -> None:
    (card,) = h.store.open_interrupts(cid)
    h.store.answer_interrupt(card.id, "answered", {"decision": decision})
    resume = {
        "kind": card.kind,
        "toolCallId": card.tool_call_id,
        "tool": card.payload.get("tool", "ask_user"),
        "arguments": card.payload.get("arguments", {}),
        "decision": decision,
        **more,
    }
    _then(h, cid, "resume", resume=resume)


@scene
def _thinks_reads_and_answers(tmp: Path) -> tuple[Harness, str]:
    """Thinking, text, a call named early in the stream, exact counts."""
    clock = Clock()
    bars = ToolCall("c1", "get_bars", {"ticker": "AAPL.US"})

    def step(n: int, _messages: list[ChatMessage]) -> list[Any]:
        if n == 1:
            return [
                ReasoningDelta("I need "),
                0.4,
                ReasoningDelta("prices."),
                1.2,
                "Let me look. ",
                ToolCallDelta("c1", "get_bars"),
                _turn("", bars, prompt_tokens=900, completion_tokens=30, eval_ms=500, load_ms=20),
            ]
        return [
            ReasoningDelta("Now sum up."),
            "The price ",
            2.0,
            "is there.",
            _turn("", prompt_tokens=950, completion_tokens=12, eval_ms=400, model_digest="d1"),
        ]

    h, cid = _set(tmp, ClockModel(clock, step), clock=clock, input_kw={"thinking": True})
    _once(h, cid, "look at AAPL.US")
    return h, cid


@scene
def _markup_reasoning_and_calls(tmp: Path) -> tuple[Harness, str]:
    """A think block and a tool call written as text."""
    markup = '<tool_call>{"name": "get_portfolio", "arguments": {}}</tool_call>'
    model = StreamModel(
        calls=[
            ["<think>hm</think>", markup, _turn()],
            ['<tool_call>{"name": "get_por', _turn()],
            ["Cash is there.", _turn()],
        ]
    )
    h, cid = _set(tmp, model)
    _once(h, cid)
    return h, cid


@scene
def _card_confirmed(tmp: Path) -> tuple[Harness, str]:
    """An action waits, a second call in the step is not run, yes runs it."""
    stop = call("engage_kill_switch", {"reason": "test"}, id="k1")
    model = FakeChatModel(
        turns=[Script(calls=(stop, call("get_portfolio", id="c2"))), Script(text="Stopped.")]
    )
    h, cid = _set(tmp, model, tools=("risk",), confirm_details=lambda name, args: {"lines": []})
    _once(h, cid, "stop all trading")
    _decide(h, cid, "confirm")
    return h, cid


@scene
def _card_declined(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(
        turns=[
            Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),)),
            Script(text="Left as it is."),
        ]
    )
    h, cid = _set(tmp, model, tools=("risk",))
    _once(h, cid, "stop all trading")
    _decide(h, cid, "decline")
    return h, cid


@scene
def _card_confirmed_after_the_account_became_read_only(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(
        turns=[
            Script(calls=(call("engage_kill_switch", {"reason": "test"}, id="k1"),)),
            Script(text="It was not run."),
        ]
    )
    h, cid = _set(tmp, model, tools=("risk",))
    _once(h, cid, "stop all trading")
    h.store.update(cid, mode="research")
    _decide(h, cid, "confirm")
    return h, cid


@scene
def _alert_made(tmp: Path) -> tuple[Harness, str]:
    """A write the person allowed runs at once: a change, a created object, an audit row."""
    alert = call("create_price_alert", {"ticker": "AAPL.US", "above": 5}, id="a1")
    model = FakeChatModel(turns=[Script(calls=(alert,)), Script(text="The alert is set.")])
    h, cid = _set(tmp, model, tools=("alerts",), allow="create_price_alert")
    _once(h, cid, "alert me on AAPL.US")
    return h, cid


@scene
def _alert_asks_first_then_is_remembered(tmp: Path) -> tuple[Harness, str]:
    alert = call("create_price_alert", {"ticker": "AAPL.US"}, id="a1")
    model = FakeChatModel(turns=[Script(calls=(alert,)), Script(text="Set.")])
    h, cid = _set(tmp, model, tools=("alerts",))
    h.store.update(cid, mode="ask", ask_before_change=1)
    _once(h, cid, "alert me on AAPL.US")
    h.store.allow_tool(cid, "create_price_alert")
    _decide(h, cid, "confirm")
    return h, cid


@scene
def _writes_refused(tmp: Path) -> tuple[Harness, str]:
    """The write rate, then a check that breaks."""
    asked: list[str] = []

    def check(call_id: str, _tool: str) -> str | None:
        asked.append(call_id)
        if len(asked) == 2:
            raise RuntimeError("no")
        return "Not run: too many changes."

    calls = tuple(call("create_price_alert", {"ticker": f"T{n}"}, id=f"a{n}") for n in (1, 2))
    model = FakeChatModel(turns=[Script(calls=calls), Script(text="Neither ran.")])
    h, cid = _set(tmp, model, tools=("alerts",), allow="create_price_alert", write_check=check)
    _once(h, cid, "alert me on T1 and T2")
    return h, cid


@scene
def _research_only(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(
        turns=[
            Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}, id="a1"),)),
            Script(text="I can only read."),
        ]
    )
    h, cid = _set(tmp, model, tools=("alerts",), gate=Gate(True, True, None, None))
    _once(h, cid, "alert me on AAPL.US")
    return h, cid


@scene
def _calls_that_cannot_run(tmp: Path) -> tuple[Harness, str]:
    """Not offered, unknown, bad JSON, a wrong type, an unknown argument."""
    calls = (
        call("engage_kill_switch", {"reason": "x"}, id="b1"),
        call("no_such_tool", {}, id="b2"),
        call("get_bars", {"_raw": "{oops"}, id="b3"),
        call("get_bars", {"ticker": 7}, id="b4"),
        call("create_price_alert", {"ticker": "A", "colour": "red"}, id="b5"),
    )
    model = FakeChatModel(turns=[Script(calls=calls), Script(text="None of them ran.")])
    h, cid = _set(tmp, model, tools=("alerts",))
    _once(h, cid)
    return h, cid


@scene
def _tools_that_fail(tmp: Path) -> tuple[Harness, str]:
    """A plain failure, a crash, a lock error, then one that works after all."""

    class Failing(FakeBridge):
        async def call(
            self, name: str, arguments: dict[str, Any], progress: Progress | None = None
        ) -> ToolOutcome:
            if arguments.get("ticker") == "CRASH":
                self.calls.append((name, dict(arguments)))
                raise ValueError("boom")
            return await super().call(name, arguments, progress)

    bridge = Failing()
    bridge.fail_with["get_portfolio"] = "no book"
    bridge.fail_with["get_bars"] = "database is locked"
    model = FakeChatModel(
        turns=[
            Script(
                calls=(
                    call("get_portfolio", id="c1"),
                    call("get_bars", {"ticker": "CRASH"}, id="c2"),
                    call("get_bars", {"ticker": "BUSY"}, id="c3"),
                )
            ),
            Script(text="Three reads failed."),
        ]
    )
    h, cid = _set(tmp, model, bridge=bridge)
    _once(h, cid, "look at CRASH and BUSY")
    return h, cid


@scene
def _tool_reports_progress(tmp: Path) -> tuple[Harness, str]:
    bridge = FakeBridge()
    bridge.progress_steps = [
        (0.0, {"message": "half", "pct": 50.4, "jobId": "j1"}),
        (0.0, {"message": "too soon", "pct": 60}),
    ]
    model = FakeChatModel(turns=[Script(calls=(call("get_bars", id="c1"),)), Script(text="Read.")])
    h, cid = _set(tmp, model, bridge=bridge)
    _once(h, cid)
    return h, cid


@scene
def _long_result_is_shortened(tmp: Path) -> tuple[Harness, str]:
    bridge = FakeBridge()
    bridge.content["get_bars"] = {"items": [{"day": n, "close": n / 2} for n in range(200)]}
    model = FakeChatModel(turns=[Script(calls=(call("get_bars", id="c1"),)), Script(text="Many.")])
    h, cid = _set(tmp, model, bridge=bridge, max_tool_result_chars=1000)
    _once(h, cid)
    return h, cid


@scene
def _same_call_three_times(tmp: Path) -> tuple[Harness, str]:
    again = [Script(calls=(call("get_portfolio", id=f"c{n}"),)) for n in range(3)]
    h, cid = _set(tmp, FakeChatModel(turns=[*again, Script(text="What I found.")]))
    _once(h, cid)
    return h, cid


@scene
def _out_of_steps_then_keep_going(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_portfolio", id="c1"),)),
            Script(calls=(call("get_bars", {"ticker": "A"}, id="c2"),)),
            Script(text="So far this."),
            Script(text="And the rest."),
        ]
    )
    h, cid = _set(tmp, model, max_steps=2)
    _once(h, cid, "look at $A")
    carried = h.store.turns_of(cid)[-1].extra["flags"].get("carried")
    _then(h, cid, "keep_going", extra_steps=2, carried=carried)
    return h, cid


@scene
def _out_of_time(tmp: Path) -> tuple[Harness, str]:
    """Slow reads use the time for work, the rest goes to an answer."""
    clock = Clock()
    bridge = JobBridge(1.0, clock=clock, read_seconds=70)
    h, cid = _set(
        tmp, ClockModel(clock, _reads), clock=clock, bridge=bridge, turn_deadline_seconds=300
    )
    _once(h, cid, "look at T1 T2 T3 T4 T5 T6")
    return h, cid


@scene
def _out_of_time_in_the_middle_of_a_step(tmp: Path) -> tuple[Harness, str]:
    """The first read uses the time up, the second is named as not read, and
    the model gives no last answer: the code writes it."""
    clock = Clock()
    bridge = JobBridge(1.0, clock=clock, read_seconds=290)

    def step(_n: int, _messages: list[ChatMessage]) -> list[Any]:
        return [_turn("", *(call("get_bars", {"ticker": t}, id=t) for t in ("A", "B")))]

    model = ClockModel(clock, step, closing=[ModelError("gone")])
    h, cid = _set(tmp, model, clock=clock, bridge=bridge, turn_deadline_seconds=300)
    _once(h, cid, "look at $A and $B")
    return h, cid


@scene
def _deadline_cuts_the_answer(tmp: Path) -> tuple[Harness, str]:
    clock = Clock()

    def step(_n: int, _messages: list[ChatMessage]) -> list[Any]:
        return ["The answer so far", 400.0, " and more", _turn()]

    h, cid = _set(tmp, ClockModel(clock, step), clock=clock, turn_deadline_seconds=300)
    _once(h, cid)
    return h, cid


@scene
def _deadline_cuts_a_named_call(tmp: Path) -> tuple[Harness, str]:
    clock = Clock()

    def step(_n: int, _messages: list[ChatMessage]) -> list[Any]:
        return [ToolCallDelta("c1", "get_bars"), 400.0, _turn()]

    h, cid = _set(tmp, ClockModel(clock, step), clock=clock, turn_deadline_seconds=300)
    _once(h, cid)
    return h, cid


@scene
def _waits_for_a_job(tmp: Path) -> tuple[Harness, str]:
    clock = Clock()
    wait = call("wait_for_job", {"job_id": "j1", "timeout_seconds": 60}, id="w1")

    def step(n: int, _messages: list[ChatMessage]) -> list[Any]:
        return [_turn("", wait)] if n == 1 else ["The test is done.", _turn()]

    bridge = JobBridge(25.0, clock=clock)
    h, cid = _set(tmp, ClockModel(clock, step), clock=clock, bridge=bridge, tools=("jobs",))
    _once(h, cid)
    return h, cid


def _stopped(h: Harness, cid: str, ready: Callable[[], Any], text: str = "hello") -> None:
    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await until(ready)
            assert await h.runtime.stop(tid)

    run(go)


@scene
def _stopped_while_it_writes(tmp: Path) -> tuple[Harness, str]:
    model = StreamModel(calls=[[ReasoningDelta("hm"), "Partial ", "answer", ("sleep", 30)]])
    h, cid = _set(tmp, model)

    def written() -> bool:
        return any(w.get("delta", "").endswith("answer") for w in h.wire(cid))

    _stopped(h, cid, written)
    return h, cid


@scene
def _stopped_while_it_thinks(tmp: Path) -> tuple[Harness, str]:
    h, cid = _set(tmp, StreamModel(calls=[[ReasoningDelta("hm"), ("sleep", 30)]]))
    _stopped(h, cid, lambda: any(w.get("delta") == "hm" for w in h.wire(cid)))
    return h, cid


@scene
def _stopped_while_it_reads(tmp: Path) -> tuple[Harness, str]:
    calls = (call("get_bars", id="c1"), call("get_portfolio", id="c2"))
    h, cid = _set(tmp, FakeChatModel(turns=[Script(calls=calls)]), bridge=FakeBridge(delay=30))
    _stopped(h, cid, lambda: h.bridge.calls)
    return h, cid


@scene
def _stopped_while_it_changes_something(tmp: Path) -> tuple[Harness, str]:
    alert = call("create_price_alert", {"ticker": "AAPL.US"}, id="a1")
    h, cid = _set(
        tmp,
        FakeChatModel(turns=[Script(calls=(alert,))]),
        tools=("alerts",),
        allow="create_price_alert",
        bridge=FakeBridge(write_delay=2.0),
    )
    _stopped(h, cid, lambda: h.bridge.calls, "alert me on AAPL.US")
    return h, cid


@scene
def _model_fails(tmp: Path) -> tuple[Harness, str]:
    h, cid = _set(tmp, StreamModel(calls=[["Half an ", ModelError("the server went away")]]))
    _once(h, cid)
    return h, cid


@scene
def _model_says_nothing(tmp: Path) -> tuple[Harness, str]:
    h, cid = _set(tmp, StreamModel(calls=[[]]))
    _once(h, cid)
    return h, cid


@scene
def _model_stays_silent(tmp: Path) -> tuple[Harness, str]:
    model = StreamModel(calls=[[("sleep", 30)]])
    h, cid = _set(tmp, model, first_byte_timeout_seconds=0.2)
    _once(h, cid)
    return h, cid


@scene
def _answer_repeats_itself(tmp: Path) -> tuple[Harness, str]:
    line = "The price went up and then the price went down again. "
    h, cid = _set(tmp, StreamModel(calls=[["Look. ", *[line] * 8, _turn()]]))
    _once(h, cid)
    return h, cid


@scene
def _answer_cut_then_continued(tmp: Path) -> tuple[Harness, str]:
    model = StreamModel(
        calls=[["A long", _turn("", finish_reason="length")], [" answer.", _turn()]]
    )
    h, cid = _set(tmp, model)
    _once(h, cid)
    _then(h, cid, "continue", continue_text="A long")
    return h, cid


@scene
def _only_thinking(tmp: Path) -> tuple[Harness, str]:
    model = StreamModel(calls=[[ReasoningDelta("hm"), _turn("", finish_reason="length")]])
    h, cid = _set(tmp, model)
    _once(h, cid)
    return h, cid


@scene
def _claims_what_it_did_not_do(tmp: Path) -> tuple[Harness, str]:
    said = "I created a price alert for AAPL.US."
    h, cid = _set(tmp, FakeChatModel(turns=[Script(text=said), Script(text=said)]))
    _once(h, cid)
    return h, cid


@scene
def _advises_to_buy(tmp: Path) -> tuple[Harness, str]:
    said = "You should buy AAPL.US now."
    h, cid = _set(
        tmp, FakeChatModel(turns=[Script(text=said), Script(text=said), Script(text=said)])
    )
    _once(h, cid)
    return h, cid


@scene
def _nudges(tmp: Path) -> tuple[Harness, str]:
    said = "This is an amazing opportunity! I am 90% confident."
    h, cid = _set(tmp, FakeChatModel(turns=[Script(text=said), Script(text=said)]))
    _once(h, cid)
    return h, cid


def _safe_turns() -> list[Script]:
    return [
        Script(calls=(_draft(cid="d0"),)),
        Script(calls=(call("search_instruments", {"q": "a"}, id="s1"),)),
        Script(calls=(_draft(cid="d1"),)),
        Script(calls=(call("get_news", {"tickers": ["AAA.US"]}, id="n1"),)),
        Script(calls=(call("draft_order", {"ticker": "AAA.US", "side": "buy"}, id="d2"),)),
        Script(text="One order is suggested."),
    ]


@scene
def _order_suggested(tmp: Path) -> tuple[Harness, str]:
    """No ticker found yet, then a draft with its card, then outside text
    that locks changes."""

    def suggest(draft: str, call_id: str, holder: int | None, sources: list[str]) -> dict[str, Any]:
        return {"draftId": draft, "toolCallId": call_id, "on": holder, "sources": sources}

    h, cid = _set(
        tmp,
        FakeChatModel(turns=_safe_turns()),
        bridge=SafeBridge(),
        tools=("orders", "calendars"),
        turn_kw={"suggest": suggest},
    )
    _once(h, cid, "buy one AAA.US")
    return h, cid


@scene
def _order_nobody_asked_for(tmp: Path) -> tuple[Harness, str]:
    h, cid = _set(
        tmp, FakeChatModel(turns=_safe_turns()), bridge=SafeBridge(), tools=("orders", "calendars")
    )
    _once(h, cid, "how is AAA.US doing?")
    return h, cid


@scene
def _another_persons_book(tmp: Path) -> tuple[Harness, str]:
    def cross(_tool: str, arguments: dict[str, Any]) -> tuple[bool, str | None]:
        if arguments.get("ticker") == "BREAK":
            raise RuntimeError("no")
        mine = arguments.get("ticker") != "THEIRS"
        return not mine, None if mine else "Not run: name the person first."

    calls = tuple(call("get_bars", {"ticker": t}, id=t) for t in ("MINE", "THEIRS", "BREAK"))
    model = FakeChatModel(turns=[Script(calls=calls), Script(text="One was read.")])
    h, cid = _set(tmp, model, turn_kw={"cross_user": cross})
    _once(h, cid, "look at MINE, THEIRS and BREAK")
    return h, cid


@scene
def _asks_the_person(tmp: Path) -> tuple[Harness, str]:
    picks = [{"id": "g", "label": "Growth"}, {"id": "i", "label": "Income"}]
    ask = {"prompt": "Which one?", "kind": "choices", "choices": picks}
    model = FakeChatModel(
        turns=[
            Script(calls=(call("ask_user", {"prompt": "Your password?"}, id="q0"),)),
            Script(calls=(call("ask_user", ask, id="q1"),)),
            Script(text="Thanks."),
        ]
    )
    h, cid = _set(tmp, model)
    _play(h, cid, ["g"])
    return h, cid


@scene
def _asks_which_portfolio_then_which_listing(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(
        turns=[
            Script(calls=(call("search_instruments", {"q": "shell"}, id="s1"),)),
            Script(calls=(call("get_portfolio", {}, id="p1"),)),
            Script(calls=(call("get_pnl", {"ticker": "SHEL.LSE"}, id="p2"),)),
            Script(text="Read."),
        ]
    )
    h, cid = _set(tmp, model, bridge=AskBridge())
    _play(h, cid, ["pf_b", "SHEL.US"], portfolios=TWO_BOOKS)
    return h, cid


@scene
def _will_not_say_which(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(
        turns=[
            Script(calls=(call("get_portfolio", {}, id="p1"),)),
            Script(calls=(call("search_instruments", {"q": "shell"}, id="s1"),)),
            Script(calls=(call("get_bars", {"tickers": ["SHEL.LSE"]}, id="b1"),)),
            Script(text="Nothing was read."),
        ]
    )
    h, cid = _set(tmp, model, bridge=AskBridge())
    _play(h, cid, [None, None], portfolios=TWO_BOOKS)
    return h, cid


@scene
def _skill_runs_its_steps(tmp: Path) -> tuple[Harness, str]:
    """One step asks, the pick runs it and the rest, then only a summary."""
    steps = ("get_portfolio", "create_price_alert", "get_pnl")
    model = FakeChatModel(turns=[Script(text="Growth is up.")])
    h, cid = _set(
        tmp, model, bridge=AskBridge(), tools=("alerts",), input_kw={"skill_steps": steps}
    )
    _play(h, cid, ["pf_a"], portfolios=TWO_BOOKS)
    return h, cid


@scene
def _plan_and_own_tools(tmp: Path) -> tuple[Harness, str]:
    """The tools the chat answers itself."""
    figure = {"kind": "position_value", "inputs": {"quantity": 2, "price": 3}}
    items = [{"text": "Read", "status": "active"}, {"text": "Sum up", "status": "pending"}]
    model = FakeChatModel(
        turns=[
            Script(
                calls=(
                    call("update_plan", {"items": items}, id="m1"),
                    call("update_plan", {"items": 3}, id="m2"),
                    call("enable_tool_category", {"category": "alerts"}, id="m3"),
                    call("enable_tool_category", {"category": "nope"}, id="m4"),
                    call("load_skill", {"name": "mine"}, id="m5"),
                    call("load_skill", {"name": "other"}, id="m6"),
                    call("search_my_chats", {"query": "nothing"}, id="m7"),
                    call(COMPUTE_TOOL, figure, id="m8"),
                    call(COMPUTE_TOOL, {"kind": "nope"}, id="m9"),
                )
            ),
            Script(text="Set up."),
        ]
    )
    h, cid = _set(tmp, model, turn_kw={"skill_loader": {"mine": "Do it."}.get})
    _once(h, cid)
    return h, cid


@scene
def _asks_about_a_past_day(tmp: Path) -> tuple[Harness, str]:
    class Dated(FakeBridge):
        async def tools(self) -> list[ToolInfo]:
            schema = {"type": "object", "properties": {"as_of": {"type": "string"}}}
            return [ToolInfo("get_portfolio", "book", schema, True, False, False)]

    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", id="c1"),)), Script(text="Ok.")]
    )
    h, cid = _set(
        tmp,
        model,
        bridge=Dated(),
        turn_kw={"wall_ms": lambda: 1_767_225_600_000},
        input_kw={"write_intent": True},
    )
    _once(h, cid, "what did I hold on 2025-06-30?")
    return h, cid


@scene
def _message_joins_the_turn(tmp: Path) -> tuple[Harness, str]:
    model = FakeChatModel(turns=[Script(calls=(call("get_bars", id="c1"),)), Script(text="Both.")])
    h, cid = _set(tmp, model, bridge=FakeBridge(delay=2.0))

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "first")
            await until(lambda: h.bridge.calls)
            h.store.enqueue(cid, OWNER, "c-steer-001", "and also this", [], [], None)
            assert h.runtime.steer(tid) == "step"
            await h.runtime.wait(tid)

    run(go)
    return h, cid


@scene
def _paused_for_an_update_then_finished(tmp: Path) -> tuple[Harness, str]:
    alert = call("create_price_alert", {"ticker": "AAPL.US"}, id="a1")
    model = FakeChatModel(turns=[Script(calls=(alert,)), Script(text="The alert is set.")])
    h, cid = _set(
        tmp,
        model,
        tools=("alerts",),
        allow="create_price_alert",
        bridge=FakeBridge(write_delay=2.0),
    )
    kept: list[dict[str, Any]] = []
    whole = h.runtime._pause_data = lambda _plan, state: kept.append(state.carry()) or {}
    assert whole

    async def go() -> None:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "alert me on AAPL.US")
            await until(lambda: h.bridge.calls)
            h.runtime.begin_drain(0)
            await h.runtime.wait(tid)
            h.runtime.lift_drain()
            assert h.store.settle_paused(tid, status="paused", outcome="continued")

    run(go)
    _then(h, cid, "message", carried=json.loads(json.dumps(kept[0])))
    return h, cid


@scene
def _older_messages_leave_the_prompt(tmp: Path) -> tuple[Harness, str]:
    """A summary, a chip, notes, the parts of the prompt, then a full context."""
    model = FakeChatModel(turns=[Script(text="One."), Script(text="Two."), Script(text="Three.")])
    h, cid = _set(
        tmp,
        model,
        num_ctx=6144,
        max_tokens=256,
        turn_kw={"system_extra": "\nExtra.", "system_tail": "\nNow is now."},
        input_kw={"notes": ("A standing note.",)},
    )
    _once(h, cid, "first")
    path = h.store.all_messages(cid)
    h.store.save_summary(cid, path[-1].id, path[-1].id, "They said hello.")
    _once(h, cid, "second", refs=[{"kind": "ticker", "id": "AAA.US", "label": "Triple A"}])
    return h, cid


# ---- the test ---------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(SCENES))
def test_a_turn_leaves_the_same_record(tmp_path: Path, name: str):
    with capture_logs() as logs:
        h, cid = SCENES[name](tmp_path)
    logged = [
        e["event"]
        for e in logs
        if str(e["event"]).startswith("assistant.") and e["event"] not in TOOL_LIST_LINES
    ]
    got = record(h, cid, logged)
    path = RECORDS / f"{name}.txt"
    if os.environ.get("STONKS_UPDATE_GOLDEN"):
        path.parent.mkdir(exist_ok=True)
        path.write_text(got, encoding="utf-8", newline="\n")
    assert got.splitlines() == path.read_text(encoding="utf-8").splitlines()


def test_every_record_has_a_scene():
    assert {p.stem for p in RECORDS.glob("*.txt")} == set(SCENES)

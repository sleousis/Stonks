"""The live layer of the chat (docs/design/assistant-chat.md, Live events):
the phase on the first delta, reasoning segments, early tool calls, tool
summaries, live usage, the plan, stop acks, send now and the one-read
snapshot a reattaching console uses (CHAT-STREAM, CHAT-THINK, CHAT-TOOL,
CHAT-QUEUE, CHAT-SAFE)."""

from __future__ import annotations

import json
import threading
import time

from stonks.assistant import catalog, guard
from stonks.assistant.events import ChatEvent
from stonks.assistant.model import ModelTurn, ReasoningDelta, ToolCall, ToolCallDelta
from stonks.assistant.turn.words import RESEARCH_ONLY
from stonks.store.state import SqliteState

from .chat_support import OWNER, FakeBridge, StreamModel, harness, run, types, until


def _custom(wire, name):
    return [w["value"] for w in wire if w.get("name") == name]


def _index(names, wanted, start=0):
    return names.index(wanted, start)


def _text(h, cid):
    """The answer text stored on the stream so far."""
    h.events.flush(cid)
    rows = h.events.replay(cid, 0) or []
    return "".join(w["delta"] for w in rows if w["type"] == "TEXT_MESSAGE_CONTENT")


def _bars_then_text():
    """Think, call get_bars, think again, then answer (acceptance 3.7.1)."""
    call = ToolCall("c1", "get_bars", {"ticker": "AAPL.US", "interval": "1d"})
    return StreamModel(
        calls=[
            [
                ReasoningDelta("I need prices."),
                ToolCallDelta("c1", "get_bars"),
                ModelTurn(
                    text="",
                    tool_calls=(call,),
                    finish_reason="tool_calls",
                    prompt_tokens=100,
                    completion_tokens=12,
                    eval_ms=400,
                ),
            ],
            [
                ReasoningDelta("They rose."),
                "AAPL rose ",
                "2%.",
                ModelTurn(
                    text="AAPL rose 2%.",
                    finish_reason="stop",
                    prompt_tokens=160,
                    completion_tokens=9,
                    eval_ms=300,
                ),
            ],
        ]
    )


def _run_once(h, cid, text="go"):
    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, text)
            await h.runtime.wait(tid)
        return tid

    return run(go)


def test_interleaved_thinking_tool_and_text_go_out_in_order(tmp_path):
    h = harness(tmp_path, _bars_then_text())
    cid = h.conversation()
    _run_once(h, cid, "look at AAPL.US")
    wire = h.wire(cid)
    names = types(wire)

    r0 = next(w for w in wire if w["type"] == "REASONING_START")
    assert r0["segment"] == 0
    first_status = [w["value"]["phase"] for w in wire if w.get("name") == "stonks.status"]
    # the phase follows what arrives: thinking first, never chosen up front
    assert first_status[:2] == ["queued", "thinking"]

    start = _index(names, "TOOL_CALL_START")
    exact = next(
        i
        for i, w in enumerate(wire)
        if w.get("name") == "stonks.usage" and not w["value"]["estimated"]
    )
    assert start < exact, "TOOL_CALL_START goes out before the call's done line"
    assert names.count("TOOL_CALL_START") == 1
    assert _index(names, "TOOL_CALL_ARGS") > start

    metas = _custom(wire, "stonks.tool_meta")
    running, done = metas[0], metas[-1]
    assert running["status"] == "running"
    assert running["startedAt"] > 0 and running["argsSummary"] == "AAPL.US · daily"
    assert (running["index"], running["total"]) == (1, 1)
    assert done["status"] == "done" and done["resultSummary"] == "2 fields"
    assert "durationMs" in done and done["argsSummary"] == "AAPL.US · daily"

    tool_status = next(v for v in _custom(wire, "stonks.status") if v["phase"] == "tool")
    assert tool_status["label"] == "Pulling prices for AAPL.US · daily"

    seg1_start = next(w for w in wire if w["type"] == "REASONING_START" and w["segment"] == 1)
    seg1_end = next(w for w in wire if w["type"] == "REASONING_END" and w["segment"] == 1)
    assert wire.index(seg1_start) > _index(names, "TOOL_CALL_RESULT")
    assert seg1_end["durationMs"] >= 0

    text_start = _index(names, "TEXT_MESSAGE_START")
    writing = next(
        i
        for i, w in enumerate(wire)
        if w.get("name") == "stonks.status" and w["value"]["phase"] == "writing"
    )
    assert text_start < writing < _index(names, "TEXT_MESSAGE_CONTENT")

    finished = wire[-1]
    assert finished["type"] == "RUN_FINISHED"
    usage = finished["usage"]
    assert usage["completionTokens"] == 21 and usage["promptTokens"] == 260
    assert usage["modelCalls"] == 2 and usage["elapsedMs"] >= 0 and "toolMs" in usage

    # the segments are kept on their messages, in order, with the part they follow
    segments = [
        seg
        for m in h.store.all_messages(cid)
        for seg in (m.meta or {}).get("reasoningSegments", [])
    ]
    assert [(s["segment"], s["text"], s["afterPartIndex"]) for s in segments] == [
        (0, "I need prices.", -1),
        (1, "They rose.", 0),
    ]
    steps = [w["stepName"] for w in wire if w["type"] == "STEP_STARTED"]
    assert steps == ["step:1", "step:2"]


def test_usage_goes_out_at_most_once_a_second_and_ends_exact(tmp_path):
    now = [0.0]

    def clock():
        now[0] += 0.05
        return now[0]

    words = [f"w{i} " for i in range(80)]
    model = StreamModel(
        calls=[[*words, ModelTurn(text="".join(words), completion_tokens=80, eval_ms=1600)]]
    )
    h = harness(tmp_path, model, clock=clock)
    cid = h.conversation()
    _run_once(h, cid)
    usage = _custom(h.wire(cid), "stonks.usage")
    estimated = [u for u in usage if u["estimated"]]
    assert len(estimated) >= 2
    gaps = [b["elapsedMs"] - a["elapsedMs"] for a, b in zip(estimated, estimated[1:], strict=False)]
    assert all(g >= 1000 for g in gaps), gaps
    assert usage[-1]["estimated"] is False and usage[-1]["completionTokens"] == 80
    assert usage[-1]["tokensPerSecond"] == 50.0


def test_stop_answers_at_once_with_an_ack_before_the_end(tmp_path):
    model = StreamModel(calls=[["Thinking about it ", ("sleep", 30)]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: _text(h, cid) == "Thinking about it ")
            started = time.monotonic()
            assert await h.runtime.stop(tid, wait=False)
            took = time.monotonic() - started
            await h.runtime.wait(tid)
        return took

    took = run(go)
    assert took < 0.1
    wire = h.wire(cid)
    names = types(wire)
    ack = _index(names, "stonks.stop_ack")
    assert wire[ack]["value"]["writeRunning"] is False
    assert wire[ack + 1]["value"]["phase"] == "stopping"
    assert ack < _index(names, "RUN_FINISHED")
    assert wire[-1]["result"]["ending"] == "stopped"


def test_stop_during_a_write_says_it_finishes_first(tmp_path):
    call = ToolCall("w1", "create_price_alert", {"ticker": "AAPL.US", "above": 200})
    model = StreamModel(
        calls=[[ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")]]
    )
    h = harness(tmp_path, model, bridge=FakeBridge(write_delay=1.0))
    cid = h.conversation(categories=["alerts"])
    # the person said "don't ask again": an alert otherwise waits (CHAT-GENUI-15)
    h.store.allow_tool(cid, "create_price_alert")

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await until(lambda: h.bridge.calls)  # the write has started
            await h.runtime.stop(tid, wait=False)
            await h.runtime.wait(tid)

    run(go)
    wire = h.wire(cid)
    ack = next(w for w in wire if w.get("name") == "stonks.stop_ack")
    assert ack["value"]["writeRunning"] is True
    phases = [v["phase"] for v in _custom(wire, "stonks.status")]
    assert "finishing_write" in phases
    assert h.bridge.finished == ["create_price_alert"], "the write ran to its end"
    assert wire[-1]["result"]["ending"] == "stopped"


def test_running_snapshot_and_replay_rebuild_a_turn(tmp_path):
    model = StreamModel(calls=[[ReasoningDelta("Hmm."), "Partial ", "answer", ("sleep", 30)]])
    h = harness(tmp_path, model)
    cid = h.conversation()
    seen = {}

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: _text(h, cid) == "Partial answer")  # both chunks are stored
            seen["snap"] = h.store.running_snapshot(cid)
            seen["tid"] = tid
            await h.runtime.stop(tid)

    run(go)
    snap = seen["snap"]
    assert snap.turn is not None and snap.turn.id == seen["tid"]
    assert snap.status is not None and snap.status["phase"] == "writing"
    assert snap.usage is not None and snap.usage["estimated"] is True
    replay = h.events.replay(cid, snap.start_seq - 1)
    assert replay is not None and replay[0]["type"] == "RUN_STARTED"
    upto = [w for w in replay if w["seq"] <= snap.last_seq]
    text = "".join(w["delta"] for w in upto if w["type"] == "TEXT_MESSAGE_CONTENT")
    thought = "".join(w["delta"] for w in upto if w["type"] == "REASONING_MESSAGE_CONTENT")
    assert text == "Partial answer" and thought == "Hmm."


def test_a_turn_ending_between_reads_never_loses_run_finished(tmp_path):
    """The snapshot reads the turn and lastSeq in one transaction. A run
    that is still running in it has its RUN_FINISHED after lastSeq."""
    h = harness(tmp_path, StreamModel())
    cid = h.conversation()
    tid = h.store.start_turn(
        cid,
        OWNER,
        kind="message",
        user_message_id=None,
        model="m",
        prompt_version="t",
        thinking=False,
    )
    h.events.append(cid, ChatEvent("run_started", {"userMessageId": 1}, run_id=tid))
    stop = threading.Event()
    failures: list[str] = []

    def reader():
        while not stop.is_set():
            snap = h.store.running_snapshot(cid)
            rows = h.events.replay(cid, 0) or []
            finished = [w["seq"] for w in rows if w["type"] == "RUN_FINISHED"]
            if snap.turn is not None and finished and finished[0] <= snap.last_seq:
                failures.append(f"running at lastSeq {snap.last_seq}, finished at {finished[0]}")

    thread = threading.Thread(target=reader)
    thread.start()
    time.sleep(0.05)
    # the runner's order: the row is finished, then RUN_FINISHED is written
    h.store.finish_turn(tid, status="done", outcome="answered")
    h.events.append(cid, ChatEvent("done", {"ending": "answered"}, run_id=tid))
    time.sleep(0.05)
    stop.set()
    thread.join()
    assert failures == []
    final = h.store.running_snapshot(cid)
    assert final.turn is None and final.last_seq == h.events.last_seq(cid)


def test_research_mode_refuses_writes_and_suggestions(tmp_path):
    h = harness(tmp_path, StreamModel())
    with SqliteState(tmp_path / "state.sqlite") as s:
        g = guard.gate_for(s, OWNER, h.cfg.envelope, mode="research")
    assert g.research_only and not g.order_tools and g.reason == "Research only"

    call = ToolCall("w1", "create_price_alert", {"ticker": "AAPL.US"})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            ["Done.", ModelTurn(text="Done.")],
        ]
    )
    h.model_box[0] = model
    cid = h.conversation(categories=["alerts"])
    h.store.update(cid, mode="research")
    _run_once(h, cid, "look at AAPL.US")
    metas = _custom(h.wire(cid), "stonks.tool_meta")
    assert metas[-1]["status"] == "not_run"
    assert h.bridge.calls == []
    # research hides every write from the model; a call to one anyway is
    # refused with the research reason, not as an unknown tool
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert json.loads(tool_row.content)["error"] == RESEARCH_ONLY
    # the row's reason leaves out "Not run: ": the console adds the status word
    assert metas[-1]["reason"] == RESEARCH_ONLY.removeprefix("Not run: ")


def test_a_not_offered_tool_reason_does_not_repeat_not_run(tmp_path):
    """ACHAT-E2E-11 found "Not run: Not run: the tool ..." on a tool row: the
    server reason carried the status word the console's C-TOOL-6 adds again."""
    call = ToolCall("w1", "create_price_alert", {"ticker": "AAPL.US"})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            ["Done.", ModelTurn(text="Done.")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _run_once(h, cid, "look at AAPL.US")
    metas = _custom(h.wire(cid), "stonks.tool_meta")
    assert metas[-1]["status"] == "not_run"
    assert metas[-1]["reason"] == (
        "the tool 'create_price_alert' is in the alerts category, which is off in this chat."
        " Turn it on with enable_tool_category('alerts')."
    )
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert json.loads(tool_row.content)["error"].startswith("Not run: ")


def test_modes_allowed_keep_viewers_and_halted_desks_at_research():
    open_gate = guard.Gate(False, True, None, None)
    halted = guard.Gate(True, False, None, "Stop trading is on")
    assert guard.modes_allowed(role="trader", gate=open_gate) == ("ask", "auto", "research")
    assert guard.modes_allowed(role="viewer", gate=open_gate) == ("research",)
    assert guard.modes_allowed(role="deputy", gate=open_gate) == ("research",)
    assert guard.modes_allowed(role="admin", gate=halted) == ("research",)


def test_mode_reads_the_old_switch_for_older_chats(tmp_path):
    h = harness(tmp_path, StreamModel())
    cid = h.conversation()
    assert h.store.conversation(cid).mode == "auto"
    h.store.update(cid, ask_before_change=1)
    assert h.store.conversation(cid).mode == "ask"
    h.store.update(cid, mode="research")
    assert h.store.conversation(cid).mode == "research"


def test_dont_ask_again_runs_the_tool_without_a_card_but_never_orders(tmp_path):
    assert catalog.can_remember("create_price_alert")
    assert not catalog.can_remember("draft_order")
    assert not catalog.can_remember("engage_kill_switch")
    call = ToolCall("w1", "create_price_alert", {"ticker": "AAPL.US"})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            ["Made.", ModelTurn(text="Made.")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation(categories=["alerts"])
    h.store.update(cid, mode="ask", ask_before_change=1)
    h.store.allow_tool(cid, "create_price_alert")
    _run_once(h, cid, "look at AAPL.US")
    assert h.bridge.calls == [("create_price_alert", {"ticker": "AAPL.US"})]


def test_steer_joins_the_running_turn_before_its_next_model_call(tmp_path):
    call = ToolCall("c1", "get_portfolio", {})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            ["Both done.", ModelTurn(text="Both done.")],
        ]
    )
    h = harness(tmp_path, model, bridge=FakeBridge(delay=0.4))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "first")
            await until(lambda: h.bridge.calls)  # the tool runs now
            h.store.enqueue(cid, OWNER, "c-steer-001", "and also this", [], [], None)
            assert h.runtime.steer(tid) == "step"
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    second = model.requests[1]
    users = [m.content for m in second if m.role == "user"]
    assert users[-1] == "and also this", "the steered message reaches the next model call"
    wire = h.wire(cid)
    echo = next(v for v in _custom(wire, "stonks.user_message") if v.get("steered"))
    assert echo["text"] == "and also this"
    assert h.store.queued(cid) == []
    assert h.store.turn(tid).status == "done"


def test_steer_while_writing_the_answer_stops_and_starts_a_new_turn(tmp_path):
    model = StreamModel(
        calls=[["Writing the answer ", ("sleep", 30)], ["Next.", ModelTurn(text="Next.")]]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: _text(h, cid) == "Writing the answer ")  # the answer streams
            h.store.enqueue(cid, OWNER, "c-steer-002", "change of plan", [], [], None)
            assert h.runtime.steer(tid) == "restart"
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    assert h.store.turn(tid).outcome == "stopped"
    assert h.store.conversation(cid).queue_hold is None, "the steered message is not held"


def test_plan_is_its_own_event_and_never_a_tool_row(tmp_path):
    items = [
        {"text": "Read the book", "status": "active"},
        {"text": "Pull prices", "status": "pending"},
        {"text": "Sum up", "status": "pending"},
    ]
    call = ToolCall("p1", "update_plan", {"items": items})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            ["Plan set.", ModelTurn(text="Plan set.")],
        ]
    )
    h = harness(tmp_path, model)
    cid = h.conversation()
    _run_once(h, cid)
    wire = h.wire(cid)
    plans = _custom(wire, "stonks.plan")
    assert [i["status"] for i in plans[-1]["items"]] == ["active", "pending", "pending"]
    assert [i["id"] for i in plans[-1]["items"]] == ["1", "2", "3"]
    names = types(wire)
    assert "TOOL_CALL_START" not in names and "stonks.tool_meta" not in names
    # the model's history stays valid: the call has an answer
    tool_row = next(m for m in h.store.all_messages(cid) if m.role == "tool")
    assert json.loads(tool_row.content)["ok"] is True
    assert "update_plan" in [s.name for s in catalog.meta_specs()]


def test_plan_items_are_cleaned():
    assert isinstance(catalog.plan_items({}), str)
    items = catalog.plan_items(
        {"items": [{"text": "a", "status": "active"}, {"text": "b", "status": "active"}]}
    )
    assert [i["status"] for i in items] == ["active", "pending"]
    assert catalog.plan_items({"items": [{"text": "  ", "status": "done"}]}) == (
        "every step needs text"
    )


def test_tool_progress_is_throttled_to_once_a_second(tmp_path):
    now = [0.0]

    def clock():
        return now[0]

    bridge = FakeBridge()
    steps = []
    for pct in (10, 20, 30):
        steps.append((0.01, {"pct": pct, "message": f"trial {pct}", "jobId": "job_1"}))
    bridge.progress_steps = steps
    call = ToolCall("c1", "get_portfolio", {})
    model = StreamModel(
        calls=[
            [ModelTurn(text="", tool_calls=(call,), finish_reason="tool_calls")],
            ["ok", ModelTurn(text="ok")],
        ]
    )
    h = harness(tmp_path, model, bridge=bridge, clock=clock)
    cid = h.conversation()
    _run_once(h, cid)
    progress = _custom(h.wire(cid), "stonks.tool_progress")
    # the fake clock never moves: only the first update passes the throttle
    assert progress == [{"toolCallId": "c1", "message": "trial 10", "pct": 10, "jobId": "job_1"}]


def test_a_cold_model_shows_loading_after_a_quiet_start(tmp_path):
    model = StreamModel(calls=[[("sleep", 1.8), "Hi", ModelTurn(text="Hi")]])

    async def not_loaded():
        return False

    h = harness(tmp_path, model, model_loaded=not_loaded)
    cid = h.conversation()
    _run_once(h, cid)
    phases = _custom(h.wire(cid), "stonks.status")
    loading = [v for v in phases if v["phase"] == "loading_model"]
    assert loading and loading[0]["model"] == "stream"
    assert phases[-1]["phase"] == "writing"


def test_old_clients_see_the_same_event_shapes(tmp_path):
    """New fields are optional: a plain answer has no segment on its text
    and no START duplicate; every known event keeps its keys."""
    from stonks.assistant.agui import to_agui

    out = to_agui(
        ChatEvent(
            "tool_call",
            {"toolCallId": "c", "toolCallName": "t", "parentMessageId": 1, "arguments": {}},
            run_id="r",
        ),
        "cnv",
    )
    assert [w["type"] for w in out] == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END"]
    out = to_agui(ChatEvent("reasoning_start", {"messageId": 1}, run_id="r"), "cnv")
    assert "segment" not in out[0]

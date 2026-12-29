"""Failure and resilience rows of the agentic chat (CHAT-FAIL-5, -6, -8,
-16, -18, -19, -20). Fake model, fake bridge, no network."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest

from stonks.assistant.errors import classify
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.model import ChatMessage, ModelChunk, ModelError, ToolCall, ToolSpec
from stonks.assistant.runtime.recovery import recover
from stonks.assistant.settings import AssistantConfig
from stonks.production.halts import OPERATIONAL_CHECKS, list_halts, sync_operational_halt
from stonks.production.health import HealthCheck, HealthReport
from stonks.store.state import SqliteState

from .chat_support import OWNER, FakeBridge, StreamModel, harness, run, until


def _text_so_far(h, cid):
    h.events.flush(cid)
    rows = h.events.replay(cid, 0) or []
    return "".join(w["delta"] for w in rows if w["type"] == "TEXT_MESSAGE_CONTENT")


@dataclass
class ClosingModel(StreamModel):
    """A stream that records when the model request is closed."""

    closed_at: list[float] = field(default_factory=list[float])

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        try:
            async for chunk in super().stream(
                messages, tools, max_tokens=max_tokens, temperature=temperature, think=think
            ):
                yield chunk
        finally:
            self.closed_at.append(time.monotonic())


# ---- CHAT-FAIL-5: Stop closes the model request within a second --------------------------


def test_stop_closes_the_model_request_within_a_second(tmp_path):
    model = ClosingModel(calls=[["Half ", "said", ("sleep", 30), " never"]])
    h = harness(tmp_path, model)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: _text_so_far(h, cid) == "Half said")
            started = time.monotonic()
            await h.runtime.stop(tid)
            return tid, started

    tid, started = run(go)
    assert model.closed_at and model.closed_at[0] - started < 1.0
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.content == "Half said" and leaf.status == "stopped"
    assert h.store.turn(tid).outcome == "stopped"


# ---- CHAT-FAIL-6: valid history after a stop or a crash -----------------------------------


def _unanswered(messages: list[ChatMessage]) -> set[str]:
    asked = {c.id for m in messages if m.role == "assistant" for c in m.tool_calls}
    answered = {m.tool_call_id for m in messages if m.role == "tool"}
    return asked - answered


def test_the_turn_after_a_stopped_read_sends_every_call_answered(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("get_portfolio", id="r1"),)), Script(text="Fine.")]
    )
    h = harness(tmp_path, model, bridge=FakeBridge(delay=10))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await until(lambda: h.bridge.calls)
            await h.runtime.stop(tid)
            h.bridge.delay = 0
            nxt, _ = h.start(cid, "and now?")
            await h.runtime.wait(nxt)

    run(go)
    sent = model.requests[-1][0]
    assert any(c.id == "r1" for m in sent if m.role == "assistant" for c in m.tool_calls)
    assert _unanswered(sent) == set()


def test_a_call_left_without_an_answer_is_sent_as_cancelled(tmp_path):
    model = FakeChatModel(turns=[Script(text="Fine.")])
    h = harness(tmp_path, model)
    cid = h.conversation()
    user = h.store.add_message(cid, "user", "hi", parent_id=None)
    h.store.add_message(
        cid, "assistant", "", parent_id=user, tool_calls=(ToolCall("lost", "get_bars", {}),)
    )

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "again")
            await h.runtime.wait(tid)

    run(go)
    sent = model.requests[-1][0]
    (answer,) = [m for m in sent if m.role == "tool" and m.tool_call_id == "lost"]
    assert json.loads(answer.content) == {"ok": False, "error": "cancelled"}
    assert _unanswered(sent) == set()


# ---- CHAT-FAIL-8: a write running at Stop finishes and its card says so --------------------


def test_a_write_at_stop_finishes_its_card_shows_done_and_cleanup_runs(tmp_path):
    model = FakeChatModel(
        turns=[Script(calls=(call("create_price_alert", {"ticker": "AAPL.US"}, id="w1"),))]
    )
    bridge = FakeBridge(write_delay=0.5)
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation(categories=["alerts"])
    # a new alert waits on its preview (CHAT-GENUI-15): "don't ask again" lets it run
    h.store.allow_tool(cid, "create_price_alert")

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, "look at AAPL.US")
            await until(lambda: bridge.calls)
            await h.runtime.stop(tid)
            return tid

    tid = run(go)
    assert bridge.finished == ["create_price_alert"]
    metas = [w["value"] for w in h.wire(cid) if w.get("name") == "stonks.tool_meta"]
    final = [m for m in metas if m.get("toolCallId") == "w1"][-1]
    assert final["status"] == "done"
    names = [w["name"] for w in h.wire(cid) if w["type"] == "CUSTOM"]
    ack = next(w for w in h.wire(cid) if w.get("name") == "stonks.stop_ack")
    assert ack["value"]["writeRunning"] is True and "stonks.stop_ack" in names
    # the bridge's cleanup ran although the turn was cancelled
    assert bridge.closed
    assert h.store.turn(tid).outcome == "stopped"


# ---- CHAT-FAIL-16: each failure has its own code and a fix line ---------------------------


@pytest.mark.parametrize(
    ("text", "code", "fix"),
    [
        (
            'model endpoint answered HTTP 404: {"error":"model \'gemma4:e4b\' not found"}',
            "model_not_found",
            "ollama pull gemma4:e4b",
        ),
        ("model server error: CUDA error: out of memory", "model_oom", "smaller model"),
        (
            "model endpoint answered HTTP 503: server busy",
            "model_overloaded",
            "OLLAMA_NUM_PARALLEL",
        ),
        ("model server not reachable: ConnectError", "model_offline", "ollama serve"),
        (
            "model endpoint answered HTTP 400: invalid message role tool",
            "invalid_history",
            "conversation id",
        ),
    ],
)
def test_each_model_failure_has_its_own_code_and_fix_line(text, code, fix):
    failure = classify(ModelError(text))
    assert failure.code == code
    assert failure.admin_fix and fix in failure.admin_fix


def test_a_failed_turn_keeps_the_fix_line_for_admins(tmp_path):
    error = ModelError('model endpoint answered HTTP 404: {"error":"model \'qwen9\' not found"}')
    h = harness(tmp_path, StreamModel(calls=[[error]]))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
            return tid

    turn = h.store.turn(run(go))
    assert turn.error_code == "model_not_found"
    assert "Fix: Run ollama pull qwen9" in (turn.error_detail or "")
    # the person sees the plain sentence only
    last = next(w for w in reversed(h.wire(cid)) if w["type"] == "RUN_ERROR")
    assert "ollama" not in last["message"]


# ---- CHAT-FAIL-18: an assistant outage never opens the operational halt --------------------


def test_an_assistant_outage_never_opens_the_operational_halt(tmp_path):
    assert not [c for c in OPERATIONAL_CHECKS if "assistant" in c or "model" in c]
    checks = [
        HealthCheck("assistant", False, "the model server is not running"),
        HealthCheck("assistant_model", False, "model_offline"),
        HealthCheck("assistant:slot", False, "stuck"),
    ]
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        report = HealthReport(checks=checks, checked_at=datetime.now(UTC))
        assert sync_operational_halt(state, report) is None
        assert list_halts(state) == []


# ---- CHAT-FAIL-19: slow mode raises the idle timeout ---------------------------------------


def test_slow_mode_raises_the_idle_timeout():
    from stonks.assistant.settings import slow_mode

    cfg = AssistantConfig(base_url="http://model.test/v1", idle_timeout_seconds=30)
    assert slow_mode(cfg, "gpu") is cfg
    assert slow_mode(cfg, None) is cfg
    slow = slow_mode(cfg, "partial")
    assert slow.idle_timeout_seconds == 30 * cfg.slow_mode_idle_factor
    assert slow_mode(cfg, "cpu").idle_timeout_seconds == slow.idle_timeout_seconds
    # the first byte bound and the turn deadline stay as set
    assert slow.first_byte_timeout_seconds == cfg.first_byte_timeout_seconds
    assert slow.turn_deadline_seconds == cfg.turn_deadline_seconds


def test_the_placement_counts_only_for_the_chats_own_model():
    from stonks.assistant.settings import loaded_placement

    snap = {"loaded": "gemma4:e4b", "placement": "partial"}
    assert loaded_placement(snap, "gemma4:e4b") == "partial"
    assert loaded_placement(snap, "qwen3.5:9b") is None
    assert loaded_placement({"loaded": None, "placement": None}, "gemma4:e4b") is None


# ---- CHAT-FAIL-20: a restart leaves an interrupted answer with Retry ----------------------


def test_a_turn_interrupted_before_any_answer_gets_an_interrupted_line(tmp_path):
    h = harness(tmp_path, FakeChatModel())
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
    user = h.store.add_message(cid, "user", "hi", parent_id=None, turn_id=tid)

    assert recover(h.store, h.events) == 1
    leaf = h.store.message(h.store.conversation(cid).active_leaf_id)
    assert leaf.role == "assistant" and leaf.parent_id == user
    assert leaf.status == "interrupted" and leaf.meta.get("ending") == "interrupted"
    assert h.store.turn(tid).status == "interrupted"


def test_a_partial_answer_cut_by_a_restart_keeps_its_text_and_ending(tmp_path):
    h = harness(tmp_path, FakeChatModel())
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
    user = h.store.add_message(cid, "user", "hi", parent_id=None, turn_id=tid)
    answer = h.store.add_message(
        cid, "assistant", "Half", parent_id=user, turn_id=tid, status="streaming"
    )

    recover(h.store, h.events)
    msg = h.store.message(answer)
    assert msg.content == "Half" and msg.status == "interrupted"
    assert msg.meta.get("ending") == "interrupted"
    assert h.store.conversation(cid).active_leaf_id == answer

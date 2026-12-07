"""The per-conversation event log: seq, coalescing, replay, reset, fan-out (design 6.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import anyio

from stonks.assistant.agui import to_agui
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.events import ChatEvent
from stonks.assistant.runtime import eventlog as eventlog_module
from stonks.assistant.runtime.eventlog import EventLog

from .chat_support import OWNER, make_state, run


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _setup(tmp_path, window=300.0):
    factory = make_state(tmp_path)
    store = ChatStore(factory)
    clock = Clock()
    log = EventLog(factory, to_agui, reattach_window_seconds=lambda: window, monotonic=clock)
    cid = store.create(OWNER).id
    return store, log, clock, cid


def _delta(mid: int, text: str, run_id: str = "trn_1") -> ChatEvent:
    return ChatEvent("text_delta", {"messageId": mid, "delta": text}, run_id=run_id)


def test_seq_counts_up_per_conversation(tmp_path):
    store, log, _, cid = _setup(tmp_path)
    other = store.create(OWNER).id
    a = log.append(cid, ChatEvent("run_started", {"userMessageId": 1, "kind": "message"}, "trn_1"))
    b = log.append(cid, ChatEvent("text_start", {"messageId": 2}, "trn_1"))
    c = log.append(other, ChatEvent("text_start", {"messageId": 3}, "trn_2"))
    assert (a, b, c) == ([1], [2], [1])
    assert log.last_seq(cid) == 2


def test_deltas_coalesce_until_another_event(tmp_path):
    _, log, _, cid = _setup(tmp_path)
    assert log.append(cid, _delta(5, "Hel")) == []
    assert log.append(cid, _delta(5, "lo")) == []
    seqs = log.append(cid, ChatEvent("text_end", {"messageId": 5}, "trn_1"))
    assert seqs == [1, 2]
    wire = log.replay(cid, 0)
    assert wire[0]["type"] == "TEXT_MESSAGE_CONTENT" and wire[0]["delta"] == "Hello"


def test_deltas_flush_after_50ms_or_2kb(tmp_path):
    _, log, clock, cid = _setup(tmp_path)
    log.append(cid, _delta(5, "a"))
    clock.t = 0.06
    log.flush_due()
    assert log.last_seq(cid) == 1
    assert log.append(cid, _delta(5, "x" * 2100)) == [2]


def test_reasoning_and_text_never_merge(tmp_path):
    _, log, _, cid = _setup(tmp_path)
    log.append(cid, ChatEvent("reasoning_delta", {"messageId": 5, "delta": "hmm"}, "trn_1"))
    log.append(cid, _delta(5, "Hi"))
    log.flush(cid)
    kinds = [w["type"] for w in log.replay(cid, 0)]
    assert kinds == ["REASONING_MESSAGE_CONTENT", "TEXT_MESSAGE_CONTENT"]


def test_replay_after_a_seq(tmp_path):
    _, log, _, cid = _setup(tmp_path)
    for i in range(5):
        log.append(cid, ChatEvent("text_start", {"messageId": i}, "trn_1"))
    assert [w["seq"] for w in log.replay(cid, 2)] == [3, 4, 5]
    assert log.replay(cid, 5) == []


def test_swept_events_give_a_reset(tmp_path):
    _, log, _, cid = _setup(tmp_path, window=1)
    log.append(cid, ChatEvent("run_started", {"userMessageId": 1, "kind": "message"}, "trn_1"))
    log.append(cid, ChatEvent("done", {"ending": "answered", "assistantMessageId": 2}, "trn_1"))
    log.seal_run(cid, "trn_1")
    assert log.sweep(datetime.now(UTC) + timedelta(seconds=5)) == 2
    assert log.replay(cid, 0) is None

    async def go():
        sub = log.open(cid, 0)
        first = await sub.next(wait_seconds=1)
        sub.close()
        return first

    first = run(go)
    assert first["name"] == "stonks.reset" and first["value"] == {"reason": "buffer_expired"}


def test_a_running_run_is_never_swept(tmp_path):
    _, log, _, cid = _setup(tmp_path, window=1)
    log.append(cid, ChatEvent("run_started", {"userMessageId": 1, "kind": "message"}, "trn_1"))
    assert log.sweep(datetime.now(UTC) + timedelta(days=1)) == 0


def test_subscriber_gets_replay_then_live_without_gaps_or_doubles(tmp_path):
    _, log, _, cid = _setup(tmp_path)
    log.append(cid, ChatEvent("text_start", {"messageId": 1}, "trn_1"))
    log.append(cid, ChatEvent("text_start", {"messageId": 2}, "trn_1"))

    async def go():
        sub = log.open(cid, 1)
        log.append(cid, ChatEvent("text_start", {"messageId": 3}, "trn_1"))
        got = [await sub.next(wait_seconds=1) for _ in range(2)]
        sub.close()
        return got

    got = run(go)
    assert [w["seq"] for w in got] == [2, 3]


def test_two_devices_see_the_same_events(tmp_path):
    _, log, _, cid = _setup(tmp_path)

    async def go():
        a = log.open(cid, None)
        b = log.open(cid, None)
        log.append(cid, ChatEvent("text_start", {"messageId": 1}, "trn_1"))
        out = (await a.next(wait_seconds=1), await b.next(wait_seconds=1))
        a.close()
        b.close()
        return out

    x, y = run(go)
    assert x == y and x["seq"] == 1


def test_a_slow_subscriber_is_dropped_not_blocking(tmp_path, monkeypatch):
    monkeypatch.setattr(eventlog_module, "SUBSCRIBER_BUFFER", 3)
    _, log, _, cid = _setup(tmp_path)

    async def go():
        sub = log.open(cid, None)
        for i in range(10):
            log.append(cid, ChatEvent("text_start", {"messageId": i}, "trn_1"))
        got = []
        while True:
            body = await sub.next(wait_seconds=1)
            if body is None:
                break
            got.append(body)
        return sub.dropped, len(got)

    dropped, n = run(go)
    assert dropped and n == 3
    assert log.last_seq(cid) == 10  # the writer never waited


def test_deleting_a_chat_resets_its_streams(tmp_path):
    _, log, _, cid = _setup(tmp_path)

    async def go():
        sub = log.open(cid, None)
        log.close_conversation(cid)
        first = await sub.next(wait_seconds=1)
        second = await sub.next(wait_seconds=1)
        return first, second

    first, second = run(go)
    assert first["value"] == {"reason": "deleted"} and second is None


def test_idle_subscriber_times_out_for_a_heartbeat(tmp_path):
    _, log, _, cid = _setup(tmp_path)

    async def go():
        sub = log.open(cid, None)
        try:
            await sub.next(wait_seconds=0.05)
        except TimeoutError:
            return True
        finally:
            sub.close()
        return False

    assert run(go)
    assert anyio  # imported for the async helpers above

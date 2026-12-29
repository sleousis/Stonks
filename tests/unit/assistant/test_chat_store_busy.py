"""A busy data store during a tool call (CHAT-FAIL-21): one retry after a
short wait, then the card says "Data store busy, try again" and the model
gets a plain tool error. Never a crash."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.tools import Progress, ToolOutcome
from stonks.assistant.turn.words import STORE_BUSY

from .chat_support import FakeBridge, harness, run


def _metas(wire: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [w["value"] for w in wire if w.get("name") == "stonks.tool_meta"]


def _turn(tmp_path, bridge: FakeBridge):
    model = FakeChatModel(turns=[Script(calls=(call("get_portfolio"),)), Script(text="Busy.")])
    h = harness(tmp_path, model, bridge=bridge)
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid)
            await h.runtime.wait(tid)
        return tid

    tid = run(go)
    return h, cid, tid


def test_a_lake_busy_answer_from_the_api_is_retried_then_named_store_busy(tmp_path):
    bridge = FakeBridge()
    # what the in-process API answers for a held lake lock (code lake_busy)
    bridge.fail_with["get_portfolio"] = (
        "Busy: the market data store is busy with another write, retry in a moment"
    )
    h, cid, tid = _turn(tmp_path, bridge)
    assert len(bridge.calls) == 2
    final = [m for m in _metas(h.wire(cid)) if m["status"] != "running"]
    assert final[-1]["status"] == "failed"
    assert final[-1]["reason"] == "store_busy"
    (tool,) = [m for m in h.store.all_messages(cid) if m.role == "tool"]
    assert json.loads(tool.content)["error"] == STORE_BUSY
    assert h.store.turn(tid).status == "done"  # the turn went on and answered


def test_a_state_busy_answer_is_retried_too(tmp_path):
    bridge = FakeBridge()
    bridge.fail_with["get_portfolio"] = "the database is busy with another write"
    h, cid, _ = _turn(tmp_path, bridge)
    assert len(bridge.calls) == 2
    assert _metas(h.wire(cid))[-1]["reason"] == "store_busy"


class RaisingBridge(FakeBridge):
    """A bridge whose tool raises a raw lock error the first time."""

    def __init__(self, errors: list[BaseException]) -> None:
        super().__init__()
        self.errors = errors

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        if self.errors:
            self.calls.append((name, dict(arguments)))
            raise self.errors.pop(0)
        return await super().call(name, arguments, progress)


def test_a_raw_sqlite_lock_error_is_retried_and_then_runs(tmp_path):
    bridge = RaisingBridge([sqlite3.OperationalError("database is locked")])
    h, cid, _ = _turn(tmp_path, bridge)
    assert len(bridge.calls) == 2
    assert _metas(h.wire(cid))[-1]["status"] == "done"


def test_two_raw_lock_errors_end_as_store_busy_not_a_crash(tmp_path):
    bridge = RaisingBridge(
        [
            sqlite3.OperationalError("database is locked"),
            sqlite3.OperationalError("database is locked"),
        ]
    )
    h, cid, tid = _turn(tmp_path, bridge)
    assert len(bridge.calls) == 2
    assert _metas(h.wire(cid))[-1]["reason"] == "store_busy"
    assert h.store.turn(tid).status == "done"


def test_other_failures_keep_their_own_reason(tmp_path):
    bridge = FakeBridge()
    bridge.fail_with["get_portfolio"] = "no such portfolio"
    h, cid, _ = _turn(tmp_path, bridge)
    assert len(bridge.calls) == 1
    assert _metas(h.wire(cid))[-1]["reason"] == "no such portfolio"

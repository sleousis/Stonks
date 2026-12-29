"""Model server failures over a real loopback socket (CHAT-OBS-11): a stall
before the first token, a stall mid-stream, a dropped connection, HTTP 503,
HTTP 500 out of memory and malformed SSE. Each ends in a plain error and a
valid history within its timeout."""

from __future__ import annotations

import json
import time

import anyio
import pytest

from stonks.assistant.model import OpenAICompatibleModel
from tests.fakes.loopback_model import loopback_model

from .chat_support import harness, run

#: (scenario, error code, partial answer kept)
CASES = [
    ("stall_first", "model_first_byte_timeout", False),
    ("stall_mid", "model_idle_timeout", True),
    ("drop", "model_offline", True),
    ("busy_503", "model_overloaded", False),
    ("oom_500", "model_oom", False),
    ("malformed", "internal", False),
]

#: Every case must end well inside this (the stalls use 0.5 s timeouts).
BOUND_SECONDS = 8.0

#: Words a person must never see in an error.
TECHNICAL = ("Traceback", "httpx", "ConnectError", "RemoteProtocolError", "JSONDecodeError")


@pytest.mark.parametrize(("scenario", "code", "partial"), CASES, ids=[c[0] for c in CASES])
def test_a_model_failure_ends_plainly_with_valid_history(tmp_path, scenario, code, partial):
    with loopback_model(scenario) as url:
        model = OpenAICompatibleModel(url, "qwen3.5:9b", timeout=5.0)
        h = harness(
            tmp_path,
            model,
            base_url=url,
            # Only "stall_first" is meant to run into it: a busy machine can take
            # longer than half a second to send the first byte of the others.
            first_byte_timeout_seconds=0.5 if scenario == "stall_first" else 5.0,
            # "drop" pauses before its reset so the partial is read: no idle cut
            idle_timeout_seconds=5.0 if scenario == "drop" else 0.5,
        )
        cid = h.conversation()

        async def go():
            async with h.runtime.serve():
                tid, _ = h.start(cid, "What is AAPL at?")
                with anyio.fail_after(BOUND_SECONDS):
                    await h.runtime.wait(tid)
                return tid

        started = time.monotonic()
        tid = run(go)
        took = time.monotonic() - started

    assert took < BOUND_SECONDS
    wire = h.wire(cid)
    last = wire[-1]
    assert last["type"] == "RUN_ERROR", [w["type"] for w in wire]
    assert last["code"] == code, last
    assert not any(word in last["message"] for word in TECHNICAL), last["message"]
    assert last["partialKept"] is partial
    turn = h.store.turn(tid)
    assert turn.status == "failed" and turn.error_code == code
    # valid history: every message is closed, none is left streaming, and the
    # error stays on the answer so a reload shows it
    messages = h.store.path(cid, h.store.conversation(cid).active_leaf_id)
    assert messages[0].role == "user"
    assert all(m.status != "streaming" for m in messages)
    answer = messages[-1]
    assert answer.role == "assistant" and answer.meta["error"]["code"] == code
    assert json.dumps(answer.meta)  # stored as plain JSON

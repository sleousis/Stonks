"""Another program holds the GPU (CHAT-FAIL-22): the load fails with "The
GPU is busy with another program" and a retry time, nothing else loads into
the full GPU, and a chat retry that fails the same way waits for a person,
so the chat never loops on reloads."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from stonks.assistant.errors import ModelUnavailable, classify
from stonks.assistant.fake_ollama import GB, GEMMA, QWEN
from stonks.assistant.gpu import others_mb, parse_used_mb
from stonks.assistant.model_server import OutOfMemory
from stonks.assistant.slot import ModelSlot

from .chat_support import StreamModel, harness, run
from .test_model_slot import Rig


class GpuRig(Rig):
    def __init__(self, tmp: Path, used_mb: int | None) -> None:
        super().__init__(tmp, gpu_busy_mb=1536, gpu_busy_retry_seconds=60.0)
        self.used_mb = used_mb
        self.slot = ModelSlot(
            lambda: self.config,
            self.store,
            server_factory=lambda _cfg: self.server,
            free_ram=lambda: 64 * GB,
            gpu_used=lambda: self.used_mb,
            notify=lambda key, _title, _body: self.notified.append(key),
        )
        self.sub = self.slot.subscribe()


@pytest.fixture
def busy(tmp_path: Path) -> Iterator[GpuRig]:
    r = GpuRig(tmp_path, used_mb=6000)  # a game holds about 6 GB
    yield r
    r.slot.stop()


def test_a_load_out_of_memory_while_a_game_holds_the_gpu_is_gpu_busy(busy: GpuRig) -> None:
    slot = busy.start(GEMMA)
    busy.server.load_error[QWEN] = OutOfMemory("cudaMalloc failed: out of memory")
    rec = busy.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.error_code == "gpu_busy"
    assert rec.error == "The GPU is busy with another program"
    assert rec.retry_at is not None
    # no fallback load into the same full GPU
    assert busy.server.did("load") == [QWEN]
    # asking again before the retry time loads nothing either
    again = busy.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert again.error_code == "load_failed_recently"
    assert busy.server.did("load") == [QWEN]


def test_a_model_simply_too_big_stays_out_of_memory(tmp_path: Path) -> None:
    rig = GpuRig(tmp_path, used_mb=400)  # only the desktop holds a little
    try:
        slot = rig.start(GEMMA)
        rig.server.load_error[QWEN] = OutOfMemory("out of memory")
        rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
        assert rec.error_code == "out_of_memory"
    finally:
        rig.slot.stop()


def test_no_gpu_reading_keeps_the_out_of_memory_answer(tmp_path: Path) -> None:
    rig = GpuRig(tmp_path, used_mb=None)
    try:
        slot = rig.start(GEMMA)
        rig.server.load_error[QWEN] = OutOfMemory("out of memory")
        assert rig.ended(slot.request_switch(QWEN, requester_id="u1")).error_code == (
            "out_of_memory"
        )
    finally:
        rig.slot.stop()


def test_the_model_servers_own_memory_is_not_counted_as_another_program() -> None:
    assert others_mb(9000, 8 * 1024 * 1024 * 1024) == 808
    assert others_mb(None, 0) is None
    assert parse_used_mb("6123\n") == 6123
    assert parse_used_mb("[N/A]\n") is None
    assert parse_used_mb("") is None


def test_gpu_busy_carries_its_retry_time() -> None:
    f = classify(
        ModelUnavailable("gpu_busy", "The GPU is busy with another program", retry_in_seconds=60)
    )
    assert f.code == "gpu_busy"
    assert f.message == "The GPU is busy with another program."
    assert f.retry_after_ms == 60_000


def _error(tmp_path: Path, kind: str) -> dict:
    busy = ModelUnavailable("gpu_busy", "The GPU is busy with another program", retry_in_seconds=60)
    h = harness(tmp_path, StreamModel(calls=[[busy]]))
    cid = h.conversation()

    async def go():
        async with h.runtime.serve():
            tid, _ = h.start(cid, kind=kind)
            await h.runtime.wait(tid)

    run(go)
    return next(w for w in h.wire(cid) if w["type"] == "RUN_ERROR")


def test_a_failed_answer_counts_down_to_one_try_by_itself(tmp_path: Path) -> None:
    err = _error(tmp_path, "message")
    assert err["code"] == "gpu_busy" and err["retryAfterMs"] == 60_000


def test_a_retry_that_fails_the_same_way_waits_for_a_person(tmp_path: Path) -> None:
    err = _error(tmp_path, "retry")
    assert err["code"] == "gpu_busy" and "retryAfterMs" not in err

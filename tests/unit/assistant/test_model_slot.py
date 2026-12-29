"""The model slot: switching models on a GPU that holds one at a time
(docs/requirements/assistant-chat.md, section 23, CHAT-MODEL-*).

A fake Ollama (:class:`FakeOllama`) stands in for the server behind the
:class:`~stonks.assistant.model_server.ModelServer` seam, so every bad case runs
hermetically: a refused probe, a stuck ``/api/ps``, a missing model, a
rejected load, out of memory, a load past its bound, a CPU-only load, a
second model left loaded and a restart (CHAT-MODEL-37)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stonks.assistant.fake_ollama import GB, GEMMA, QWEN, FakeOllama
from stonks.assistant.model_server import LoadRejected, OutOfMemory
from stonks.assistant.settings import AssistantConfig, ModelSlotSettings
from stonks.assistant.slot import ModelSlot, SwitchRefused, Ticket
from stonks.assistant.switch_store import SwitchRecord, SwitchStore
from stonks.store.state import SqliteState


def until(cond: Callable[[], Any], timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("condition not met in time")


def _settings(**kw: Any) -> ModelSlotSettings:
    base: dict[str, Any] = {
        "probe_timeout_seconds": 0.3,
        "unload_timeout_seconds": 0.5,
        "load_timeout_seconds": 1.0,
        "warmup_timeout_seconds": 0.5,
        "debounce_seconds": 0.0,
        "retry_seconds": [0.2, 0.4],
        "oom_settle_seconds": 0.1,
        "refresh_after_seconds": 30.0,
        "warm_idle_seconds": 0.0,
        "memory_check": "on",
    }
    base.update(kw)
    return ModelSlotSettings(**base)


class Rig:
    def __init__(self, tmp: Path, **slot: Any) -> None:
        path = tmp / "state.sqlite"
        with SqliteState(path) as state:
            state.migrate()
        self.state_path = path
        self.store = SwitchStore(lambda: SqliteState(path))
        self.server = FakeOllama()
        self.config = AssistantConfig(
            base_url="http://127.0.0.1:11434/v1", model="gemma", slot=_settings(**slot)
        )
        self.free_ram: int | None = 64 * GB
        #: Free GPU memory now; None: no NVIDIA card or no reading.
        self.free_gpu: int | None = None
        self.notified: list[str] = []
        self.slot = ModelSlot(
            lambda: self.config,
            self.store,
            server_factory=lambda _cfg: self.server,
            free_ram=lambda: self.free_ram,
            free_gpu=lambda: self.free_gpu,
            notify=lambda key, _title, _body: self.notified.append(key),
        )
        self.sub = self.slot.subscribe()
        self.events: list[dict[str, Any]] = []

    def start(self, *loaded: str) -> ModelSlot:
        self.server.holds(*loaded)
        self.slot.start()
        until(lambda: self.slot.snapshot()["known"])
        return self.slot

    def statuses(self, switch_id: str) -> list[str]:
        self.events += self.sub.drain()
        out: list[str] = []
        for e in self.events:
            sw = e.get("switch")
            if sw and sw["id"] == switch_id and (not out or out[-1] != sw["status"]):
                out.append(sw["status"])
        return out

    def ended(self, rec: SwitchRecord, timeout: float = 5.0) -> SwitchRecord:
        until(lambda: not rec.open, timeout)
        return rec


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    r = Rig(tmp_path)
    yield r
    r.slot.stop()


def granted(ticket: Ticket, timeout: float = 5.0) -> Ticket:
    until(lambda: ticket.done, timeout)
    return ticket


# ---- a switch and its phases --------------------------------------------------------------


def test_a_switch_unloads_then_loads_and_announces_each_phase(rig: Rig) -> None:
    """CHAT-MODEL-1, -2, -3, -20: one slot unloads the old model, loads the
    new one, warms it, and every phase reaches subscribers as it starts."""
    slot = rig.start(GEMMA)
    rec = slot.request_switch(QWEN, requester_id="u1")
    assert rec.id.startswith("msw_") and rec.from_model == GEMMA
    rig.ended(rec)
    assert rec.status == "ready" and rec.load_seconds is not None
    until(lambda: rig.statuses(rec.id)[-1:] == ["ready"])
    assert rig.statuses(rec.id) == ["waiting", "unloading", "loading", "warming", "ready"]
    assert rig.server.did("unload") == [GEMMA]
    assert rig.server.did("load") == [QWEN]
    assert rig.server.did("warm") == [QWEN]
    assert [m.name for m in rig.server.loaded_models] == [QWEN]
    snap = slot.snapshot()
    assert snap["loaded"] == QWEN and snap["placement"] == "gpu"
    # the record is stored with its phase times
    stored = until(lambda: (s := rig.store.get(rec.id)) and s.status == "ready" and s)
    assert {"waiting", "unloading", "loading", "warming", "ready"} <= set(stored.phases)
    view = slot.view(rec)
    assert view["to_label"] == "Qwen3.5 9B" and view["from_label"] == "Gemma 4 12B"


def test_picking_the_loaded_model_is_ready_at_once_with_no_unload(rig: Rig) -> None:
    """CHAT-MODEL-10: a pick of the loaded model does nothing to the server."""
    slot = rig.start(GEMMA)
    rec = slot.request_switch(GEMMA, requester_id="u1")
    assert rec.status == "ready"
    assert rig.server.did("unload") == [] and rig.server.did("load") == []


def test_the_estimate_is_the_median_of_recent_loads(tmp_path: Path) -> None:
    """CHAT-MODEL-4: the median of the last loads, none before 3 loads."""
    r = Rig(tmp_path)
    try:
        now = datetime.now(UTC)
        for i, seconds in enumerate([8.0, 30.0, 9.0]):
            r.store.save(
                SwitchRecord(
                    id=f"msw_{i}",
                    requester_id="u1",
                    reason="pick",
                    from_model=GEMMA,
                    to_model=QWEN,
                    status="ready",
                    created_at=now + timedelta(seconds=i),
                    load_seconds=seconds,
                )
            )
        slot = r.start(GEMMA)
        until(lambda: slot.estimate(QWEN) is not None)
        assert slot.estimate(QWEN) == 9
        assert slot.estimate(GEMMA) is None
        view = slot.view(slot.request_switch(GEMMA, requester_id="u1"))
        assert view["first_loads"] is True
    finally:
        r.slot.stop()


def test_a_load_past_twice_the_estimate_is_slow(rig: Rig) -> None:
    """CHAT-MODEL-5: slow after twice the estimate, at least 30 s; 60 s
    with no estimate yet."""
    slot = rig.start(GEMMA)
    now = datetime.now(UTC)
    rec = SwitchRecord(
        id="msw_x",
        requester_id="u1",
        reason="pick",
        from_model=GEMMA,
        to_model=QWEN,
        status="loading",
        created_at=now - timedelta(seconds=70),
        phases={"loading": now - timedelta(seconds=61)},
    )
    view = slot.view(rec)
    assert view["slow"] is True and view["load_elapsed_seconds"] >= 61
    rec.phases["loading"] = now - timedelta(seconds=20)
    assert slot.view(rec)["slow"] is False


# ---- bounds, the stuck server and cancel -------------------------------------------------


def test_a_load_past_its_bound_ends_as_stuck_and_stops_further_loads(rig: Rig) -> None:
    """CHAT-MODEL-6 and -13: the load ends at its bound, admins are told once,
    and no other load is sent until /api/ps answers."""
    slot = rig.start(GEMMA)
    rig.server.load_seconds = 5.0  # past the 1 s bound
    started = time.monotonic()
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert time.monotonic() - started < 3.0
    assert rec.status == "failed" and rec.error_code == "stuck"
    assert rec.error == "The model server is stuck. Your admin has been told"
    until(lambda: rig.notified.count("stuck") == 1)
    # /api/ps hangs too: the next switch fails without a load
    rig.server.ps_hangs = True
    loads = len(rig.server.did("load"))
    again = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert again.error_code == "stuck" and len(rig.server.did("load")) == loads
    assert rig.notified.count("stuck") == 1  # one alert per incident
    assert ("stuck", rig.slot.health()[0][1]) and any(c == "stuck" for c, _ in slot.health())
    # it answers again: switching works
    rig.server.ps_hangs = False
    rig.server.load_seconds = 0.05
    ok = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert ok.status == "ready" and slot.snapshot()["stuck"] is None


def test_a_slow_load_that_goes_on_is_not_a_stuck_server(rig: Rig) -> None:
    """Incident 2026-12-08: a slow disk took over 90 s to load the model.
    Past the bound the load goes on in the background (it is never cut
    short), so the switch says the model is still loading, raises no stuck
    alert, and the next switch joins the load."""
    slot = rig.start(GEMMA)
    rig.server.load_seconds = 5.0  # past the 1 s bound
    rig.server.load_goes_on = True
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.status == "failed" and rec.error_code == "load_slow"
    assert rec.error is not None and "still loading" in rec.error
    assert "stuck" not in rig.notified and slot.snapshot()["stuck"] is None
    rig.server.load_seconds = 0.05
    rig.server.load_goes_on = False
    ok = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert ok.status == "ready"


def test_cancel_stops_a_load_and_loads_the_previous_model_back(rig: Rig) -> None:
    """CHAT-MODEL-7: Cancel ends the switch within 2 s, and the unloaded
    model comes back with a going-back message."""
    slot = rig.start(GEMMA)
    rig.server.load_seconds = 0.8
    rec = slot.request_switch(QWEN, requester_id="u1")
    until(lambda: rec.status == "loading")
    t0 = time.monotonic()
    slot.cancel(rec.id, requester_id="u1")
    rig.ended(rec)
    assert time.monotonic() - t0 < 2.0
    assert rec.status == "cancelled" and rec.error_code == "cancelled"
    rig.server.load_seconds = 0.05
    back = until(
        lambda: next(
            (s for s in slot._switches.values() if s.reason == "fallback" and s.status == "ready"),
            None,
        )
    )
    assert back.to_model == GEMMA and "Going back takes" in (back.notice or "")
    assert slot.snapshot()["loaded"] == GEMMA


def test_only_the_requester_or_an_admin_may_cancel(rig: Rig) -> None:
    slot = rig.start(GEMMA)
    rig.server.load_seconds = 0.5
    rec = slot.request_switch(QWEN, requester_id="u1")
    with pytest.raises(PermissionError):
        slot.cancel(rec.id, requester_id="u2")
    slot.cancel(rec.id, requester_id=None, admin=True)
    assert rig.ended(rec).status == "cancelled"


# ---- the queue ------------------------------------------------------------------------------


def test_a_turn_on_the_loaded_model_runs_at_once(rig: Rig) -> None:
    slot = rig.start(GEMMA)
    ticket = granted(slot.request_turn(GEMMA, requester_id="u1"))
    assert ticket.status == "granted" and ticket.switch_id is None
    ticket.release()


def test_a_switch_waits_for_another_persons_running_turn(rig: Rig) -> None:
    """CHAT-MODEL-9 and -25: a switch never cuts a running turn; it starts
    when the turn ends, and the waiting turn learns its place."""
    slot = rig.start(GEMMA)
    first = granted(slot.request_turn(GEMMA, requester_id="u1"))
    second = slot.request_turn(QWEN, requester_id="u2")
    time.sleep(0.2)
    assert second.status == "waiting" and rig.server.did("unload") == []
    waits = [e for e in second.drain() if e["type"] == "wait"]
    assert waits and waits[-1]["position"] == 1 and waits[-1]["others"] is True
    first.release()
    granted(second)
    assert second.status == "granted" and second.switch_id is not None
    assert rig.server.did("load") == [QWEN]
    switch = slot.get(second.switch_id)
    assert switch is not None and switch.reason == "turn" and switch.requester_id == "u2"
    second.release()


def test_quick_picks_merge_into_the_last(tmp_path: Path) -> None:
    """CHAT-MODEL-10: picks within the debounce merge, a pick back to the
    loaded model ends the waiting one with no unload."""
    r = Rig(tmp_path, debounce_seconds=0.3)
    try:
        slot = r.start(GEMMA)
        first = slot.request_switch(QWEN, requester_id="u1")
        back = slot.request_switch(GEMMA, requester_id="u1")
        assert first.status == "cancelled" and first.error_code == "superseded"
        assert back.status == "ready"
        time.sleep(0.5)
        assert r.server.did("unload") == [] and r.server.did("load") == []
    finally:
        r.slot.stop()


def test_a_pick_during_a_load_replaces_it(rig: Rig) -> None:
    """CHAT-MODEL-10: at most one load in flight; the newest pick wins."""
    rig.server.installed_models["third:1b"] = GB
    rig.config.models.append(
        rig.config.models[0].model_copy(
            update={"id": "third", "model": "third:1b", "label": "Third"}
        )
    )
    slot = rig.start(GEMMA)
    rig.server.load_seconds = 0.6
    first = slot.request_switch(QWEN, requester_id="u1")
    until(lambda: first.status == "loading")
    rig.server.load_seconds = 0.05
    second = slot.request_switch("third:1b", requester_id="u1")
    rig.ended(first)
    assert first.status == "cancelled" and first.error_code == "superseded"
    assert rig.ended(second).status == "ready"
    assert slot.snapshot()["loaded"] == "third:1b"
    # no going back after a superseded load
    assert not [s for s in slot._switches.values() if s.reason == "fallback"]


def test_scheduled_work_never_starts_a_switch_while_a_person_waits(rig: Rig) -> None:
    """CHAT-MODEL-28."""
    slot = rig.start(GEMMA)
    running = granted(slot.request_turn(GEMMA, requester_id="u0"))
    background = slot.request_turn(QWEN, requester_id=None, interactive=False)
    person = slot.request_turn(GEMMA, requester_id="u1")
    granted(person)
    assert background.status == "waiting"
    running.release()
    person.release()
    granted(background)
    assert background.status == "granted"
    switch = slot.get(background.switch_id or "")
    assert switch is not None and switch.reason == "scheduled"
    background.release()


def test_chat_turns_go_ahead_of_scheduled_work_on_the_loaded_model(rig: Rig) -> None:
    """CHAT-FAIL-10: a briefing or research call waits while a person's
    model call runs or waits, even on the model already loaded."""
    slot = rig.start(GEMMA)
    chat = granted(slot.request_turn(GEMMA, requester_id="u1"))
    background = slot.request_turn(GEMMA, requester_id=None, interactive=False)
    time.sleep(0.2)
    assert background.status == "waiting"
    # a person who asks while the briefing waits still goes first
    second = slot.request_turn(GEMMA, requester_id="u2")
    granted(second)
    assert background.status == "waiting"
    chat.release()
    time.sleep(0.2)
    assert background.status == "waiting"
    second.release()
    granted(background)
    assert background.status == "granted" and background.switch_id is None
    # with no person on the model, scheduled calls run at once
    other = granted(slot.request_turn(GEMMA, requester_id=None, interactive=False))
    assert other.status == "granted"
    background.release()
    other.release()


def test_a_dropped_turn_leaves_the_queue_but_its_switch_goes_on(rig: Rig) -> None:
    """CHAT-MODEL-23: a dropped client never cancels a switch."""
    slot = rig.start(GEMMA)
    rig.server.load_seconds = 0.4
    ticket = slot.request_turn(QWEN, requester_id="u1")
    until(lambda: ticket.switch_id is not None)
    ticket.cancel()
    switch = slot.get(ticket.switch_id or "")
    assert switch is not None
    assert rig.ended(switch).status == "ready"
    # read back by id, as a reconnecting client does
    assert until(lambda: (s := rig.store.get(switch.id)) and s.status == "ready")


# ---- failures -----------------------------------------------------------------------------------


def test_an_unreachable_server_fails_before_any_unload_and_retries(rig: Rig) -> None:
    """CHAT-MODEL-12: nothing is unloaded, the message says when it
    retries, and the retry succeeds once the server is back."""
    slot = rig.start(GEMMA)
    rig.server.down = True
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.status == "failed" and rec.error_code == "unreachable"
    assert rec.error is not None and rec.error.startswith("The model server is not answering")
    assert "Retrying in" in rec.error and rec.retry_at is not None
    assert rig.server.did("unload") == []
    rig.server.down = False
    until(lambda: rec.status == "ready", 5.0)
    assert slot.snapshot()["loaded"] == QWEN


def test_a_newer_pick_ends_the_retries_of_an_older_one(rig: Rig) -> None:
    """CHAT-MODEL-10 with CHAT-MODEL-12: the last pick wins, also over a
    failed pick that still waits for its automatic retry."""
    slot = rig.start(GEMMA)
    rig.server.down = True
    old = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert old.status == "failed" and old.retry_at is not None
    rig.server.down = False
    new = rig.ended(slot.request_switch(GEMMA, requester_id="u1"))
    assert new.status == "ready"
    time.sleep(0.5)  # past the retry
    assert old.status == "failed" and old.retry_at is None
    assert slot.snapshot()["loaded"] == GEMMA and rig.server.did("load") == []


def test_a_message_on_another_model_ends_the_retries_of_a_pick(tmp_path: Path) -> None:
    """A turn that loaded another model is a newer choice of the person."""
    rig = Rig(tmp_path, retry_seconds=[0.6])
    try:
        slot = rig.start()
        rig.server.down = True
        old = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
        rig.server.down = False
        ticket = granted(slot.request_turn(GEMMA, requester_id="u1"))
        assert ticket.status == "granted"
        ticket.release()
        time.sleep(1.0)
        assert old.status == "failed" and old.retry_at is None
        assert rig.server.did("load") == [GEMMA]
    finally:
        rig.slot.stop()


def test_another_persons_pick_keeps_the_retries(rig: Rig) -> None:
    slot = rig.start(GEMMA)
    rig.server.down = True
    mine = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    rig.server.down = False
    slot.request_switch(GEMMA, requester_id="u2")
    until(lambda: mine.status == "ready")


def test_a_turn_fails_with_the_switch_and_says_when_to_retry(rig: Rig) -> None:
    slot = rig.start(GEMMA)
    rig.server.down = True
    ticket = granted(slot.request_turn(QWEN, requester_id="u1"))
    assert ticket.status == "failed" and ticket.error_code == "unreachable"


def test_a_missing_model_keeps_the_current_one(rig: Rig) -> None:
    """CHAT-MODEL-14."""
    slot = rig.start(GEMMA)
    del rig.server.installed_models[QWEN]
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.error_code == "not_installed"
    assert rec.error == "Qwen3.5 9B is not installed on the server"
    assert rec.admin_hint == f"Run: ollama pull {QWEN}"
    assert rig.server.did("unload") == [] and slot.snapshot()["loaded"] == GEMMA
    qwen = next(m for m in slot.snapshot()["models"] if m["model"] == QWEN)
    assert qwen["installed"] is False


def test_a_rejected_load_waits_and_loads_the_default_once(rig: Rig) -> None:
    """CHAT-MODEL-15."""
    slot = rig.start(GEMMA)
    rig.server.load_error[QWEN] = LoadRejected("llama runner process has terminated")
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.error_code == "load_rejected"
    assert rec.error == "Qwen3.5 9B could not load. The model file may be damaged"
    assert "terminated" in (rec.error_detail or "")
    until(lambda: slot.snapshot()["loaded"] == GEMMA)
    assert rig.server.did("load") == [QWEN, GEMMA]
    qwen = next(m for m in slot.snapshot()["models"] if m["model"] == QWEN)
    assert qwen["failed_until"] is not None
    again = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert again.error_code == "load_failed_recently" and "Try again in" in (again.error or "")
    slot.clear_cooldown(QWEN)
    rig.server.load_error.clear()
    assert rig.ended(slot.request_switch(QWEN, requester_id="u1")).status == "ready"


def test_low_memory_refuses_before_unloading(rig: Rig) -> None:
    """CHAT-MODEL-16: free RAM below the size plus 2 GB."""
    slot = rig.start(GEMMA)
    rig.free_ram = 7 * GB  # Qwen is 6 GB, needs 8
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.error_code == "low_memory"
    assert rec.error == (
        "Not enough free memory on the server to load Qwen3.5 9B. Try again in a few minutes"
    )
    assert rig.server.did("unload") == [] and slot.snapshot()["loaded"] == GEMMA
    rig.free_ram = None  # unknown: the check is skipped, never a refusal
    assert rig.ended(slot.request_switch(QWEN, requester_id="u1")).status == "ready"


def test_the_memory_check_counts_the_gpu_memory_freed_by_the_unload(rig: Rig) -> None:
    """CHAT-MODEL-16: the GPU memory free after the unload is the free GPU
    memory now plus what the unloaded model holds. A model that fits
    there loads with no note."""
    slot = rig.start(GEMMA)  # 8 GB, all on the GPU
    rig.free_gpu = 1 * GB  # 9 GB free after the unload, Qwen is 6 GB
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.status == "ready" and rec.notice is None


def test_a_model_bigger_than_the_gpu_memory_after_the_unload_says_it_runs_slower(
    rig: Rig,
) -> None:
    """CHAT-MODEL-16: the load still starts (free RAM is enough), and the
    switch tells the person that part of the model runs on the processor."""
    rig.server.installed_models[QWEN] = 12 * GB
    slot = rig.start(GEMMA)
    rig.free_gpu = 1 * GB  # 9 GB after the unload, Qwen needs 12
    rec = slot.request_switch(QWEN, requester_id="u1")
    until(lambda: rec.status in ("loading", "warming", "ready"))
    assert rec.notice == (
        "Qwen3.5 9B does not fit in the free GPU memory, "
        "so part of it runs on the processor and answers more slowly"
    )
    assert rig.ended(rec).status == "ready"


def test_low_ram_refuses_whatever_the_gpu_holds(rig: Rig) -> None:
    """CHAT-MODEL-16: the refusal follows free RAM, the GPU reading never
    lets a load through that RAM cannot hold."""
    slot = rig.start(GEMMA)
    rig.free_gpu = 20 * GB
    rig.free_ram = 7 * GB
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.error_code == "low_memory"
    assert "GPU" in (rec.error_detail or "")
    assert rig.server.did("unload") == [] and slot.snapshot()["loaded"] == GEMMA


def test_out_of_memory_unloads_all_and_repeated_failures_pause(rig: Rig) -> None:
    """CHAT-MODEL-17."""
    slot = rig.start(GEMMA)
    rig.server.load_error[QWEN] = OutOfMemory("cudaMalloc failed: out of memory")
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.error_code == "out_of_memory"
    assert rec.error == "The server ran out of memory while loading Qwen3.5 9B"
    until(lambda: slot.snapshot()["loaded"] == GEMMA)  # the default, once
    slot.clear_cooldown()
    rig.server.load_error[QWEN] = OutOfMemory("out of memory")
    for _ in range(3):
        rig.ended(slot.request_switch(QWEN, requester_id="u1"))
        until(lambda: slot.snapshot()["switching"] is None and not slot.snapshot()["queue_length"])
    snap = slot.snapshot()
    assert snap["paused_until"] is not None
    paused = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert paused.error_code == "paused"
    assert paused.error is not None and "paused after repeated failures" in paused.error
    until(lambda: "paused" in rig.notified)
    assert any(code == "paused" for code, _ in slot.health())


def test_a_model_on_the_processor_is_reported(rig: Rig) -> None:
    """CHAT-MODEL-18 and -34."""
    slot = rig.start(GEMMA)
    rig.server.vram_share = 0.0
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.status == "ready" and rec.placement == "cpu"
    assert any(code == "no_gpu" for code, _ in slot.health())
    until(lambda: "no_gpu" in rig.notified)
    rig.server.vram_share = 0.6
    rig.ended(slot.request_switch(GEMMA, requester_id="u1"))
    assert slot.snapshot()["placement"] == "partial"
    assert any(code == "partial" for code, _ in slot.health())


def test_a_second_model_left_loaded_is_unloaded_or_warned(rig: Rig) -> None:
    """CHAT-MODEL-20."""
    slot = rig.start(GEMMA)
    # another client loads Gemma again during the load; first it goes away
    rig.server.sneaks_in = GEMMA
    rec = rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert rec.status == "ready"
    assert rig.server.did("unload") == [GEMMA, GEMMA]
    assert [m.name for m in rig.server.loaded_models] == [QWEN]
    assert slot.snapshot()["two_models"] is False
    # and when it will not go away, health warns
    rig.server.sneaks_in = QWEN
    rig.server.sneak_sticks = True
    rig.ended(slot.request_switch(GEMMA, requester_id="u1"))
    assert slot.snapshot()["two_models"] is True
    assert any(code == "two_models" for code, _ in slot.health())
    until(lambda: "two_models" in rig.notified)


def test_after_a_failure_the_slot_reads_back_what_is_loaded(rig: Rig) -> None:
    """CHAT-MODEL-19."""
    slot = rig.start(GEMMA)
    rig.server.load_error[QWEN] = LoadRejected("bad file")
    rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    assert slot.snapshot()["known"] is True


def test_a_dropped_answer_makes_the_slot_read_the_server_again(rig: Rig) -> None:
    """CHAT-MODEL-21: Ollama restarted mid-answer and lost the model; the
    next turn sees it and loads with progress."""
    slot = rig.start(GEMMA)
    rig.server.loaded_models = []
    slot.mark_unknown()
    ticket = granted(slot.request_turn(GEMMA, requester_id="u1"))
    assert ticket.status == "granted" and ticket.switch_id is not None
    assert rig.server.did("load") == [GEMMA]
    ticket.release()


def test_a_restart_marks_open_switches_interrupted(tmp_path: Path) -> None:
    """CHAT-MODEL-22."""
    r = Rig(tmp_path)
    try:
        r.store.save(
            SwitchRecord(
                id="msw_open",
                requester_id="u1",
                reason="pick",
                from_model=GEMMA,
                to_model=QWEN,
                status="loading",
                created_at=datetime.now(UTC),
            )
        )
        r.start(QWEN)
        rec = until(lambda: (s := r.store.get("msw_open")) and s.status == "interrupted" and s)
        assert rec.error == "The switch to Qwen3.5 9B was interrupted by a restart"
        assert r.slot.snapshot()["loaded"] == QWEN
    finally:
        r.slot.stop()


def test_another_server_is_left_alone(rig: Rig) -> None:
    """Not Ollama (vLLM, llama.cpp): turns go straight on, no switches."""
    rig.server.not_ollama = True
    rig.slot.start()
    ticket = granted(rig.slot.request_turn(QWEN, requester_id="u1"))
    assert ticket.status == "granted"
    with pytest.raises(SwitchRefused) as err:
        rig.slot.request_switch(QWEN, requester_id="u1")
    assert err.value.code == "not_managed"


def test_mode_off_never_touches_the_server(tmp_path: Path) -> None:
    r = Rig(tmp_path, mode="off")
    ticket = r.slot.request_turn(QWEN, requester_id="u1")
    assert ticket.status == "granted" and r.server.calls == []


def test_a_lock_to_the_default_refuses_other_picks(rig: Rig) -> None:
    """CHAT-MODEL-38."""
    rig.config = rig.config.model_copy(update={"lock_to_default": True})
    slot = rig.start(GEMMA)
    with pytest.raises(SwitchRefused) as err:
        slot.request_switch(QWEN, requester_id="u1")
    assert err.value.code == "locked"
    assert err.value.message == "Your admin set Gemma 4 12B for all chats"
    assert next(m for m in slot.snapshot()["models"] if m["model"] == QWEN)["locked"]


def test_warming_waits_for_an_idle_slot(tmp_path: Path) -> None:
    """CHAT-MODEL-27."""
    r = Rig(tmp_path, warm_idle_seconds=60.0)
    try:
        slot = r.start(GEMMA)
        ticket = granted(slot.request_turn(GEMMA, requester_id="u1"))
        assert slot.warm(QWEN, requester_id="u2") is None  # a turn runs
        ticket.release()
        assert slot.warm(QWEN, requester_id="u2") is None  # used in the last 60 s
    finally:
        r.slot.stop()
    other = tmp_path / "b"
    other.mkdir()
    r2 = Rig(other)
    try:
        slot = r2.start(GEMMA)
        rec = slot.warm(QWEN, requester_id="u2")
        assert rec is not None and rec.reason == "warm"
        assert r2.ended(rec).status == "ready"
    finally:
        r2.slot.stop()


def test_others_using_the_model_is_shown_without_names(rig: Rig) -> None:
    """CHAT-MODEL-26."""
    slot = rig.start(GEMMA)
    ticket = granted(slot.request_turn(GEMMA, requester_id="u1"))
    assert slot.snapshot("u2")["others_using"] is True
    assert slot.snapshot("u1")["others_using"] is False
    ticket.release()


def test_metrics_count_switches_loads_and_waits(rig: Rig) -> None:
    """CHAT-MODEL-36."""
    slot = rig.start(GEMMA)
    rig.ended(slot.request_switch(QWEN, requester_id="u1"))
    granted(slot.request_turn(QWEN, requester_id="u1")).release()
    text = slot.metrics_text()
    assert 'stonks_assistant_model_switches_total{outcome="ready"} ' in text
    assert f'stonks_assistant_model_load_seconds{{model="{QWEN}"}}' in text
    assert "stonks_assistant_model_queue_wait_seconds_count 1" in text
    assert "stonks_assistant_model_queue_length 0" in text


def test_a_down_server_is_reported_after_two_minutes(tmp_path: Path) -> None:
    """CHAT-MODEL-34: down after failing probes for down_after_seconds."""
    r = Rig(tmp_path, down_after_seconds=0.2)
    try:
        slot = r.start(GEMMA)
        r.server.down = True
        slot.probe_soon()
        time.sleep(0.3)
        slot._probe_ok_at = None
        slot.probe_soon()
        until(lambda: any(code == "down" for code, _ in slot.health()))
        until(lambda: "down" in r.notified)
    finally:
        r.slot.stop()


def test_a_slow_admin_notice_never_holds_up_a_turn(tmp_path: Path) -> None:
    """CHAT-MODEL-34, P49: the notice is a state write that may wait for a
    lock. A turn asked for at that moment is queued at once."""
    r = Rig(tmp_path, down_after_seconds=0.01)
    entered, leave = threading.Event(), threading.Event()

    def slow(key: str, _title: str, _body: str) -> None:
        entered.set()
        leave.wait(3.0)
        r.notified.append(key)

    r.slot._notify = slow
    try:
        slot = r.start(GEMMA)
        r.server.down = True
        slot._probe_ok_at = None
        slot.probe_soon()
        until(lambda: slot._probe_failed_since is not None)
        time.sleep(0.05)
        slot.probe_soon()
        assert entered.wait(5.0)
        started = time.monotonic()
        ticket = slot.request_turn(GEMMA, requester_id="u1")
        took = time.monotonic() - started
        ticket.cancel()
        leave.set()
        assert took < 1.0
        until(lambda: r.notified == ["down"])
    finally:
        leave.set()
        r.slot.stop()

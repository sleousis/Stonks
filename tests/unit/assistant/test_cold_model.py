"""A turn on a cold or loading model (P49, CHAT-FAIL-31..33).

The incident of 2026-12-08: the owner sent "Test" while gemma4 was not
loaded and free RAM was 3.9 GB. The model slot refused the load for low
memory within 2 s, ``slot_gate`` raised a bare ``ModelError`` with the
slot's sentence, ``classify`` found no pattern in it and the turn ended as
``internal`` ("Something went wrong while answering."), and because the
error was a ``ModelError`` nothing was logged. These tests rebuild that
path with the fake Ollama behind the slot.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
import structlog
from structlog.testing import capture_logs

from stonks.app.assistant import slot_gate
from stonks.assistant.errors import ModelUnavailable, classify
from stonks.assistant.fake import FakeChatModel, Script
from stonks.assistant.fake_ollama import GB, GEMMA
from stonks.assistant.model import ModelError
from stonks.assistant.runtime import runner
from stonks.assistant.slot import Ticket

from .chat_support import harness, run
from .test_model_slot import Rig


@pytest.fixture
def rig(tmp_path: Path):
    r = Rig(tmp_path)
    yield r
    r.slot.stop()


async def _through_gate(
    slot: Any, model: str, **kw: Any
) -> tuple[BaseException | None, list[tuple[str, dict[str, Any]]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    try:
        async with slot_gate(slot, model, "u1", lambda k, d: events.append((k, d)), **kw):
            pass
    except ModelError as exc:
        return exc, events
    return None, events


# ---- the slot gate ------------------------------------------------------------------


def test_a_cold_model_with_low_memory_says_so_in_a_plain_sentence(rig: Rig) -> None:
    """The incident: nothing loaded, free RAM below the model size plus 2 GB."""
    slot = rig.start()  # cold: nothing loaded
    rig.free_ram = int(3.9 * GB)
    error, _ = anyio.run(lambda: _through_gate(slot, GEMMA))
    assert isinstance(error, ModelUnavailable)
    f = classify(error)
    assert f.code == "model_low_memory"
    assert "could not load" in f.message and "memory" in f.message
    assert rig.server.did("load") == []


def test_a_cold_model_loads_while_the_turn_waits_and_shows_loading(rig: Rig) -> None:
    slot = rig.start()
    rig.server.load_seconds = 0.3
    error, events = anyio.run(lambda: _through_gate(slot, GEMMA))
    assert error is None
    assert any(k == "status" and d["phase"] == "loading_model" for k, d in events)
    assert rig.server.did("load") == [GEMMA]


def test_a_load_by_another_client_is_waited_for_not_called_stuck(rig: Rig) -> None:
    """Ollama answers /api/ps only after a load in progress ends (13.75 s on
    2026-12-08). A turn then waits for that load instead of failing stuck."""
    slot = rig.start()
    rig.server.load_outside(GEMMA, 0.6)  # past the 0.3 s probe bound, within the 1 s load
    error, events = anyio.run(lambda: _through_gate(slot, GEMMA))
    assert error is None, error
    assert slot.snapshot()["stuck"] is None
    assert any(k == "status" and d["phase"] == "loading_model" for k, d in events)


def test_a_failed_load_names_the_reason(rig: Rig) -> None:
    slot = rig.start()
    rig.server.load_seconds = 5.0  # past the 1 s load bound
    error, _ = anyio.run(lambda: _through_gate(slot, GEMMA))
    assert isinstance(error, ModelUnavailable)
    f = classify(error)
    assert f.code == "model_load_failed"
    assert f.message.startswith("The model could not load.")


class _NeverReady:
    """A slot whose ticket never ends."""

    def __init__(self) -> None:
        self.cancelled = False

    def request_turn(self, model: str, *, requester_id: str | None, interactive: bool) -> Ticket:
        return Ticket(
            id="tkt_1",
            model=model,
            requester_id=requester_id,
            interactive=True,
            slot=self,  # type: ignore[arg-type]
        )

    def cancel_ticket(self, ticket: Ticket) -> None:
        self.cancelled = True
        ticket.status = "cancelled"


def test_the_wait_for_a_load_has_a_limit() -> None:
    slot = _NeverReady()
    error, _ = anyio.run(lambda: _through_gate(slot, GEMMA, wait_seconds=0.3))
    assert isinstance(error, ModelUnavailable)
    f = classify(error)
    assert f.code == "model_load_failed" and "0.3 s" not in f.message
    assert "did not get ready" in f.message
    assert slot.cancelled


# ---- the turn runner ----------------------------------------------------------------


def _gate_raising(exc: BaseException):
    @asynccontextmanager
    async def gate(_owner: str, _emit: Any, _conv: str) -> AsyncIterator[None]:
        raise exc
        yield  # pragma: no cover

    return gate


def _turn_with_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc: BaseException):
    h = harness(tmp_path, FakeChatModel(turns=[Script(text="never")]))
    h.runtime.gate = _gate_raising(exc)
    cid = h.conversation()

    async def go() -> str:
        async with h.runtime.serve():
            tid, _ = h.start(cid, "Test")
            await h.runtime.wait(tid)
        return tid

    with capture_logs() as logs:
        monkeypatch.setattr(runner, "_log", structlog.get_logger(runner.__name__))
        tid = run(go)
    return h, cid, tid, logs


def test_a_turn_on_a_low_memory_server_ends_with_the_reason(tmp_path, monkeypatch) -> None:
    exc = ModelUnavailable(
        "low_memory",
        "Not enough free memory on the server to load Gemma 4 12B. Try again in a few minutes",
    )
    h, cid, tid, logs = _turn_with_gate(tmp_path, monkeypatch, exc)
    wire = h.wire(cid)
    last = next(w for w in reversed(wire) if w["type"] == "RUN_ERROR")
    assert last["code"] == "model_low_memory"
    assert "could not load" in last["message"] and "memory" in last["message"]
    turn = h.store.turn(tid)
    assert turn.status == "failed" and turn.error_code == "model_low_memory"
    kept = [m for m in h.store.all_messages(cid) if m.role == "assistant"][-1]
    assert kept.meta["error"]["message"] == last["message"]
    failed = [e for e in logs if e["event"] == "assistant.turn_failed"]
    assert failed and failed[0]["turn_id"] == tid and failed[0]["log_level"] == "error"
    assert failed[0]["code"] == "model_low_memory"


def test_every_turn_failure_is_logged_with_the_turn_and_the_error(tmp_path, monkeypatch) -> None:
    """A model error no pattern knows was not logged at all before."""
    _h, _cid, tid, logs = _turn_with_gate(
        tmp_path, monkeypatch, ModelError("something odd from the server")
    )
    failed = [e for e in logs if e["event"] == "assistant.turn_failed"]
    assert len(failed) == 1
    assert failed[0]["turn_id"] == tid and failed[0]["code"] == "internal"
    assert "ModelError" in failed[0]["error"] and "something odd" in failed[0]["error"]


# ---- the chat's warm-up -------------------------------------------------------------


def test_the_chat_warm_up_goes_through_the_slot(monkeypatch) -> None:
    """The 2026-12-08 warm-up loaded the model outside the slot, so a turn
    met a busy server the slot did not know about."""
    from stonks.app import assistant as legacy_mod
    from stonks.app.assistant_chat import AssistantChatService
    from stonks.assistant.settings import AssistantConfig
    from stonks.auth.principal import Principal

    asked: list[tuple[str, str | None]] = []

    class FakeSlot:
        def warm(self, model: str, *, requester_id: str | None) -> None:
            asked.append((model, requester_id))

    cfg = AssistantConfig(base_url="http://127.0.0.1:11434/v1", provider="ollama", model="gemma")
    svc = AssistantChatService.__new__(AssistantChatService)
    svc._legacy = SimpleNamespace(slot=FakeSlot(), model_factory=legacy_mod.default_model)
    svc.transport = None
    svc._warmed_at = 0.0
    svc._info_cache = None
    svc.runtime = SimpleNamespace(scheduler=SimpleNamespace(busy_for_other=lambda _u: False))  # type: ignore[assignment]
    monkeypatch.setattr(AssistantChatService, "config", property(lambda _s: cfg))

    def no_probe() -> Any:
        raise AssertionError("the warm-up must not load the model outside the slot")

    svc._probe = no_probe  # type: ignore[method-assign]
    principal = Principal.service("scheduler")
    anyio.run(lambda: svc.warm(principal))
    assert asked == [(cfg.model_name, principal.user_id)]

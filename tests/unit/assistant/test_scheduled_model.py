"""Briefings use the model that is loaded when their settings allow it, so
a scheduled task does not start a switch it does not need (CHAT-MODEL-28)."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any, cast

import anyio
import anyio.to_thread
import pytest

from stonks.app.assistant import AssistantService, SlotBoundModel
from stonks.assistant.briefings import BriefingSettings
from stonks.assistant.errors import ModelUnavailable
from stonks.assistant.fake import FakeChatModel
from stonks.assistant.fake_ollama import GEMMA, QWEN
from stonks.assistant.model import ChatModel
from stonks.assistant.runtime.scheduler import ModelScheduler, place_from_outside
from stonks.assistant.settings import AssistantConfig, AssistantModelSpec
from stonks.assistant.slot import ModelSlot
from stonks.store.state import SqliteState

from .chat_support import until


class _Slot:
    def __init__(self, loaded: str | None) -> None:
        self.loaded = loaded

    def loaded_model(self) -> str | None:
        return self.loaded


def _service(tmp_path: Path, loaded: str | None, **cfg: Any) -> tuple[AssistantService, list[str]]:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    config = AssistantConfig(base_url="http://127.0.0.1:11434/v1", model="gemma", **cfg)
    built: list[str] = []

    def factory(c: AssistantConfig) -> ChatModel:
        built.append(c.model_name)
        return FakeChatModel(name=c.model_name, thinking=c.thinking_on)

    context = SimpleNamespace(
        state=lambda: SqliteState(path), settings=SimpleNamespace(assistant=config)
    )
    service = AssistantService(
        cast(Any, context), model_factory=factory, slot=cast(ModelSlot, _Slot(loaded))
    )
    return service, built


def test_a_briefing_uses_the_loaded_model_when_its_settings_allow_it(tmp_path: Path) -> None:
    service, built = _service(tmp_path, QWEN)
    model = service.scheduled_model_factory(service.config, use_loaded=True)
    assert isinstance(model, SlotBoundModel)
    assert built == [QWEN]


def test_the_default_model_without_the_setting_or_with_nothing_loaded(tmp_path: Path) -> None:
    service, built = _service(tmp_path, QWEN)
    service.scheduled_model_factory(service.config)
    assert built == [GEMMA]
    service, built = _service(tmp_path, None)
    service.scheduled_model_factory(service.config, use_loaded=True)
    assert built == [GEMMA]


def test_a_loaded_model_outside_the_catalog_is_never_used(tmp_path: Path) -> None:
    """Something another client loaded is not one of the assistant's models."""
    service, built = _service(tmp_path, "llama3:8b")
    service.scheduled_model_factory(service.config, use_loaded=True)
    assert built == [GEMMA]


def test_an_admin_lock_to_the_default_model_wins(tmp_path: Path) -> None:
    """CHAT-MODEL-38: one model for all, scheduled tasks included."""
    service, built = _service(tmp_path, QWEN, lock_to_default=True)
    service.scheduled_model_factory(service.config, use_loaded=True)
    assert built == [GEMMA]


def test_the_loaded_model_keeps_the_briefing_thinking_setting(tmp_path: Path) -> None:
    models = [
        AssistantModelSpec(id="gemma", label="Gemma 4 12B", model=GEMMA, supports_thinking=True),
        AssistantModelSpec(id="qwen", label="Qwen3.5 9B", model=QWEN, cutoff=date(2025, 6, 1)),
    ]
    service, built = _service(tmp_path, QWEN, models=models, thinking_default="on")
    model = service.scheduled_model_factory(service.config, use_loaded=True)
    assert built == [QWEN]
    assert model.thinking is False  # Qwen here cannot think


def test_briefings_allow_the_loaded_model_by_default() -> None:
    assert BriefingSettings().use_loaded_model is True
    assert BriefingSettings(use_loaded_model=False).use_loaded_model is False


def test_the_briefing_config_names_the_loaded_model(tmp_path: Path) -> None:
    """The briefing's loop and turn record use the same config as its model,
    so the turn names the model that wrote it."""
    service, _ = _service(tmp_path, QWEN)
    assert service.scheduled_config(service.config, use_loaded=True).model_name == QWEN
    assert service.scheduled_config(service.config, use_loaded=False).model_name == GEMMA


# ---- one line for every model call -----------------------------------------------------------


class _Ticket:
    status = "granted"
    done = True
    error = error_code = None

    def drain(self) -> list[Any]:
        return []

    def release(self) -> None: ...

    def cancel(self) -> None: ...


class _FreeSlot(_Slot):
    def request_turn(self, model: str, **_: Any) -> _Ticket:
        return _Ticket()


async def _all(model: ChatModel) -> str:
    parts: list[str] = []
    async for chunk in model.stream([], [], max_tokens=10, temperature=0.0):
        if isinstance(chunk, str):
            parts.append(chunk)
    return "".join(parts)


def test_a_research_call_waits_behind_a_person_and_holds_up_the_next_one(tmp_path: Path) -> None:
    """The model server answers one call at a time. A research call from its
    job's thread takes a place in the chat's own line: after the person who
    talks now, and before a person who writes meanwhile, who sees the wait."""
    service, _ = _service(tmp_path, GEMMA)
    service.slot = cast(ModelSlot, _FreeSlot(GEMMA))
    scheduler = ModelScheduler()
    order: list[str] = []

    async def go() -> None:
        loop = asyncio.get_running_loop()
        service.scheduled_place = lambda limit: place_from_outside(
            scheduler, loop, "research", limit=limit
        )
        model = service.scheduled_model_factory(service.config)
        inner = cast(Any, model)._inner
        answering = Event()
        real = inner.stream

        async def slow(*args: Any, **kwargs: Any):
            order.append("research")
            await until(answering.is_set)
            async for chunk in real(*args, **kwargs):
                yield chunk

        inner.stream = slow
        async with anyio.create_task_group() as tg:
            async with scheduler.slot("interactive"):
                tg.start_soon(anyio.to_thread.run_sync, lambda: anyio.run(_all, model))
                await until(lambda: scheduler.depth)
                order.append("person")
            await until(lambda: "research" in order)
            places: list[int] = []

            async def next_person() -> None:
                async with scheduler.slot("interactive", on_position=places.append):
                    order.append("next person")

            tg.start_soon(next_person)
            await until(lambda: places)
            assert places == [1]
            answering.set()

    anyio.run(go)
    assert order == ["person", "research", "next person"]


def test_a_research_call_that_waits_too_long_says_so_and_leaves_the_line() -> None:
    scheduler = ModelScheduler()

    async def go() -> None:
        loop = asyncio.get_running_loop()
        async with scheduler.slot("interactive"):
            with pytest.raises(ModelUnavailable):
                async with place_from_outside(scheduler, loop, "research", limit=0.2):
                    raise AssertionError("it never got a place")
            await anyio.sleep(0.05)
            assert scheduler.depth == 0
        async with scheduler.slot("interactive"):
            pass

    anyio.run(go)


def test_without_a_running_server_a_research_call_needs_no_line() -> None:
    async def go() -> bool:
        async with place_from_outside(ModelScheduler(), None, "research", limit=0.1):
            return True

    assert anyio.run(go)

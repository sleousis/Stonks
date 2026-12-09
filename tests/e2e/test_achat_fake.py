"""The scripted fake model the ACHAT-E2E journeys drive (no browser).

These run in the default ``pytest`` (no ``e2e`` marker): they check that a
``[[script:NAME]]`` message plays exactly the chunks its script lists, so a
journey that fails points at the console, never at the fake.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from stonks.assistant.errors import ModelUnavailable, classify
from stonks.assistant.model import (
    ChatMessage,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolCallDelta,
)
from stonks.assistant.tools import ToolBridge, ToolInfo, ToolOutcome
from tests.e2e import fake_assistant as fake


@pytest.fixture
def scripts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    fake._PLAYED.clear()  # pyright: ignore[reportPrivateUsage]
    fake._TOOL_PLANS.clear()  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(fake, "CHUNK_PAUSE", 0.0)
    return tmp_path


def play(messages: Sequence[ChatMessage]) -> list[Any]:
    async def run() -> list[Any]:
        model = fake.KeywordChatModel()
        return [c async for c in model.stream(messages, [], max_tokens=512, temperature=0)]

    return asyncio.run(run())


def user(text: str) -> ChatMessage:
    return ChatMessage(role="user", content=text)


def test_thinking_then_text(scripts: Path) -> None:
    mark = fake.write_script(
        scripts, "think", [{"think": ["One. ", "Two. "], "text": "Done here.", "pause": 0}]
    )
    chunks = play([user(f"Go {mark}")])
    assert [c.text for c in chunks if isinstance(c, ReasoningDelta)] == ["One. ", "Two. "]
    assert "".join(c for c in chunks if isinstance(c, str)) == "Done here."
    assert isinstance(chunks[-1], ModelTurn)
    assert chunks[-1].text == "Done here."


def test_steps_follow_the_model_calls_of_the_turn(scripts: Path) -> None:
    mark = fake.write_script(
        scripts,
        "steps",
        [
            {"tools": [{"name": "get_portfolio", "early": True}], "pause": 0},
            {"text": "Second call.", "pause": 0},
        ],
    )
    first = play([user(mark)])
    assert isinstance(first[0], ToolCallDelta)
    assert first[0].name == "get_portfolio"
    done = first[-1]
    assert isinstance(done, ModelTurn)
    assert [c.name for c in done.tool_calls] == ["get_portfolio"]
    call = done.tool_calls[0]
    second = play(
        [
            user(mark),
            ChatMessage(role="assistant", tool_calls=(call,)),
            ChatMessage(role="tool", content="{}", tool_call_id=call.id, name=call.name),
        ]
    )
    assert second[-1].text == "Second call."


def test_error_times_fails_only_the_first_try(scripts: Path) -> None:
    mark = fake.write_script(
        scripts, "flaky", [{"error": "connection refused", "error_times": 1, "text": "Back."}]
    )
    with pytest.raises(ModelError):
        play([user(mark)])
    assert play([user(mark)])[-1].text == "Back."


def test_low_memory_is_the_slot_refusal(scripts: Path) -> None:
    mark = fake.write_script(scripts, "oom", [{"error": "low_memory"}])
    with pytest.raises(ModelUnavailable) as caught:
        play([user(mark)])
    assert classify(caught.value).code == "model_low_memory"


def test_cold_first_byte_reports_not_loaded(scripts: Path) -> None:
    mark = fake.write_script(scripts, "cold", [{"first_byte": 0.2, "cold": True, "text": "Hi."}])

    async def run() -> tuple[bool | None, list[Any]]:
        model = fake.KeywordChatModel()
        out: list[Any] = []

        async def consume() -> None:
            async for c in model.stream([user(mark)], [], max_tokens=512, temperature=0):
                out.append(c)

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.05)
        during = await model.loaded()
        await task
        return during, out

    during, out = asyncio.run(run())
    assert during is False
    assert out[-1].text == "Hi."


class _Inner(ToolBridge):
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def tools(self) -> list[ToolInfo]:
        return []

    async def call(self, name: str, arguments: dict[str, Any], progress: Any = None) -> ToolOutcome:
        self.calls.append(name)
        return ToolOutcome(ok=True, content={"ok": True})

    async def aclose(self) -> None:
        return None


def test_a_planned_tool_waits_and_fails(scripts: Path) -> None:
    mark = fake.write_script(
        scripts,
        "toolplan",
        [{"tools": [{"name": "get_portfolio", "delay": 0.1, "fail": "Data store busy"}]}],
    )
    play([user(mark)])
    inner = _Inner()
    bridge = fake.ProgressBridge(inner)

    async def run() -> tuple[ToolOutcome, ToolOutcome, float]:
        loop = asyncio.get_running_loop()
        start = loop.time()
        failed = await bridge.call("get_portfolio", {})
        took = loop.time() - start
        plain = await bridge.call("get_portfolio", {})
        return failed, plain, took

    failed, plain, took = asyncio.run(run())
    assert not failed.ok
    assert failed.error == "Data store busy"
    assert took >= 0.1
    assert plain.ok, "a plan is used once"
    assert inner.calls == ["get_portfolio"]


def test_auto_reply_answers_the_tool_result(scripts: Path) -> None:
    mark = fake.write_script(scripts, "auto", [{"reply": "auto"}])
    call = ToolCall(id="c1", name="create_price_alert", arguments={})
    chunks = play(
        [
            user(mark),
            ChatMessage(role="assistant", tool_calls=(call,)),
            ChatMessage(role="tool", content='{"declined": true}', tool_call_id="c1"),
        ]
    )
    assert chunks[-1].text == fake.DECLINED_ANSWER


def test_a_missing_script_greets(scripts: Path) -> None:
    assert play([user("[[script:nothing]]")])[-1].text == fake.GREETING


def test_silent_stream_silences_only_its_own_chat(monkeypatch):
    """A later scenario on the same server keeps its live frames."""
    monkeypatch.setattr(fake, "SILENT_UNTIL", [time.monotonic() + 30])
    monkeypatch.setattr(fake, "SILENT_CHATS", {"cnv_quiet"})
    assert fake.silent("cnv_quiet")
    assert not fake.silent("cnv_next")
    assert fake.silent(None)
    monkeypatch.setattr(fake, "SILENT_UNTIL", [0.0])
    assert not fake.silent("cnv_quiet")

"""What the chat says around a test of a strategy, whatever the model writes
(REQ-FLOW-AI-4, -5, -6)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import anyio
import pytest

from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.figures.facts import ToolData
from stonks.assistant.tools import ToolInfo
from stonks.assistant.turn.strategy_tests import _ended
from stonks.assistant.turn.types import BeforeTest
from stonks.strategies.flow.words import Words

from .chat_support import OBJ, FakeBridge, harness

AFTER = Words("Checks so far: 4. More checks, more luck.", "Έλεγχοι ως τώρα: 4.")


class Looks:
    def __init__(self, must_ask: bool = False, broken: bool = False) -> None:
        self.must_ask, self.broken = must_ask, broken
        self.read: list[str] = []

    def before(self, tool: str, arguments: Any) -> BeforeTest | None:
        if tool != "run_backtest":
            return None
        if self.broken:
            raise RuntimeError("no")
        return BeforeTest("Checks so far: 3.", "Έλεγχοι ως τώρα: 3.", must_ask=self.must_ask)

    def after(self, tools: Any) -> Words | None:
        self.read = [t.tool for t in tools]
        return AFTER if {"run_backtest", "get_job"} & set(self.read) else None


class Bridge(FakeBridge):
    async def tools(self) -> list[ToolInfo]:
        return [
            *await super().tools(),
            ToolInfo("run_backtest", "a test", {"type": "object"}, False, False, False),
            ToolInfo("list_portfolios", "your books", OBJ, True, False, False),
        ]


def test_a_test_that_ended_is_told_even_when_the_answer_has_no_figure():
    """REQ-FLOW-AI-5: the model cannot leave a bad test out."""

    def ended(tool: str, status: str, **arguments: Any) -> bool:
        return _ended(ToolData("c1", tool, arguments, {"id": "j1", "status": status}))

    assert ended("get_job", "succeeded", job_id="j1") and ended("run_backtest", "failed")
    assert not ended("run_backtest", "queued") and not ended("get_job", "running", job_id="j1")
    assert not ended("get_draft", "succeeded", draft_id="d1")


@dataclass
class Done:
    answers: list[str]
    calls: list[str]
    waits: bool


def _turn(tmp_path, asked: str, *script: Script, looks: Looks, allowed: str = "") -> Done:
    async def go() -> Done:
        bridge = Bridge()
        model = FakeChatModel(list(script))
        h = harness(tmp_path, model, bridge=bridge, turn_kw={"looks": looks})
        chat = h.conversation(categories=("lab",))
        if allowed:
            h.store.allow_tool(chat, allowed)
        async with h.runtime.serve():
            turn_id, _ = h.start(chat, asked)
            await h.runtime.wait(turn_id, 20)
        conv = h.store.conversation(chat)
        assert conv is not None
        path = h.store.path(chat, conv.active_leaf_id)
        waits = h.store.open_interrupts(chat)
        return Done(
            [m.content for m in path if m.role == "assistant"],
            [name for name, _ in bridge.calls],
            bool(waits),
        )

    return anyio.run(go)


TEST = Script(calls=(call("run_backtest", {"strategy_id": "s1"}),))


@pytest.mark.parametrize(
    ("asked", "before", "after"),
    [
        ("Backtest s1", "Checks so far: 3.", AFTER.en),
        ("Δοκίμασε τη στρατηγική s1", "Έλεγχοι ως τώρα: 3.", AFTER.el),
    ],
)
def test_the_count_comes_before_the_test_and_luck_after_the_figure(tmp_path, asked, before, after):
    done = _turn(tmp_path, asked, TEST, Script(text="It made 12% in the test."), looks=Looks())
    first, last = done.answers
    assert first == before
    assert last == f"It made 12% in the test.\n\n> {after}"


def test_a_test_that_only_started_carries_no_count(tmp_path):
    done = _turn(tmp_path, "Backtest s1", TEST, Script(text="It started."), looks=Looks())
    assert done.answers[-1] == "It started."


def test_enough_tests_in_a_day_ask_first_whatever_was_said_before(tmp_path):
    done = _turn(tmp_path, "Backtest s1", TEST, looks=Looks(must_ask=True), allowed="run_backtest")
    assert done.waits and done.calls == []


def test_a_count_that_fails_asks_the_person(tmp_path):
    done = _turn(tmp_path, "Backtest s1", TEST, looks=Looks(broken=True))
    assert done.waits and "could not be counted" in done.answers[0]


def test_another_tool_says_nothing(tmp_path):
    looks = Looks()
    read = Script(calls=(call("list_portfolios"),))
    done = _turn(tmp_path, "What do I have?", read, Script(text="It is up 2.5%."), looks=looks)
    assert done.answers[-1] == "It is up 2.5%." and looks.read == ["list_portfolios"]

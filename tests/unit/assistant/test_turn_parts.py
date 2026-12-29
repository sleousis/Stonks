"""The chat loop stays in small parts (CHAT-FAIL-36): the loop itself knows no
product rule, and every part keeps to its place."""

from __future__ import annotations

import ast
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from stonks.assistant.turn.kernel import run_steps

from .chat_support import run

ASSISTANT = Path(__file__).resolve().parents[3] / "src" / "stonks" / "assistant"
PARTS = sorted((ASSISTANT / "turn").glob("*.py"))
MOST_LINES = 400
KERNEL_LINES = 100
#: The turn is below these: they start it, serve it or run beside it.
ABOVE = (
    "stonks.api",
    "stonks.app",
    "stonks.cli",
    "stonks.mcp",
    "stonks.assistant.chat_loop",
    "stonks.assistant.loop",
    "stonks.assistant.runtime",
)


def _imports(path: Path) -> set[str]:
    """Every module a file imports, also inside a function."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"{path.name} has a relative import"
            found.add(node.module or "")
            found |= {f"{node.module}.{a.name}" for a in node.names}
    return found


def test_the_loop_imports_only_the_standard_library():
    kernel = ASSISTANT / "turn" / "kernel.py"
    outside = {m for m in _imports(kernel) if m.split(".")[0] not in sys.stdlib_module_names}
    assert outside == set()
    assert len(kernel.read_text(encoding="utf-8").splitlines()) <= KERNEL_LINES


@pytest.mark.parametrize("path", PARTS, ids=lambda p: p.stem)
def test_a_part_never_imports_what_is_above_it(path: Path):
    up = {m for m in _imports(path) if any(m == a or m.startswith(f"{a}.") for a in ABOVE)}
    assert up == set()


@pytest.mark.parametrize("path", [*PARTS, ASSISTANT / "chat_loop.py"], ids=lambda p: p.stem)
def test_a_part_stays_small(path: Path):
    assert len(path.read_text(encoding="utf-8").splitlines()) <= MOST_LINES


@dataclass
class _Reply:
    text: str = ""
    tool_calls: tuple[str, ...] = ()


@dataclass
class _Told:
    """Steps that answer from a list and write down what the loop asked."""

    replies: list[_Reply | None]
    #: The step the turn is over at, before the model is asked.
    over_at: int = 0
    #: A call that ends the turn, and an answer that goes back once more.
    ends: str = "end"
    weak: str = "weak"
    heard: list[str] = field(default_factory=list[str])

    async def ready(self, step: int) -> bool:
        self.heard.append(f"ready {step}")
        return step != self.over_at

    def opened(self, step: int) -> None:
        self.heard.append(f"open {step}")

    def closed(self, step: int) -> None:
        self.heard.append(f"close {step}")

    async def ask(self, step: int) -> _Reply | None:
        return self.replies[step - 1]

    async def act(self, reply: _Reply) -> bool:
        self.heard.append(f"act {' '.join(reply.tool_calls)}")
        return self.ends not in reply.tool_calls

    def ask_again(self, reply: _Reply, *, last_step: bool) -> bool:
        return reply.text == self.weak and not last_step

    async def finish(self, reply: _Reply) -> None:
        self.heard.append(f"finish {reply.text}")

    async def out_of_steps(self) -> None:
        self.heard.append("out of steps")


def _heard(told: _Told, most: int = 3) -> list[str]:
    run(lambda: run_steps(told, most))
    return told.heard


READ = _Reply(tool_calls=("read",))


def test_the_loop_runs_tools_until_there_is_an_answer():
    assert _heard(_Told([READ, _Reply("hello")])) == [
        "ready 1",
        "open 1",
        "act read",
        "close 1",
        "ready 2",
        "open 2",
        "finish hello",
        "close 2",
    ]


def test_the_loop_ends_where_a_step_says_so():
    before_the_model = _heard(_Told([READ, READ], over_at=2))
    assert before_the_model[-1] == "ready 2"
    assert _heard(_Told([None])) == ["ready 1", "open 1", "close 1"]
    assert _heard(_Told([_Reply(tool_calls=("end",))])) == [
        "ready 1",
        "open 1",
        "act end",
        "close 1",
    ]


def test_the_loop_asks_again_but_not_in_the_last_step():
    weak = _Reply("weak")
    assert _heard(_Told([weak, weak]), 2)[-2:] == ["finish weak", "close 2"]


def test_the_loop_says_when_the_steps_are_used_up():
    assert _heard(_Told([READ, READ]), 2)[-2:] == ["close 2", "out of steps"]

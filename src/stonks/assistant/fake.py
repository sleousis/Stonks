"""A scripted :class:`ChatModel` for tests and local demos.

Each call replays the next scripted turn: text (streamed word by word)
and tool calls. It records what it was sent, so tests can check the
conversation the loop built. When the script runs out it answers
``"done"``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from threading import Event
from typing import Any

import anyio

from stonks.assistant.model import (
    ChatMessage,
    ChatModel,
    ModelChunk,
    ModelError,
    ModelTurn,
    ThinkingDelta,
    ToolCall,
    ToolSpec,
)


@dataclass(frozen=True)
class Script:
    """One scripted model turn."""

    text: str = ""
    calls: tuple[ToolCall, ...] = ()
    #: Raise this instead of answering.
    error: str | None = None
    #: Sleep this long first (timeout tests).
    delay: float = 0.0
    #: Answer only once the test sets this, however slow the machine is.
    gate: Event | None = None
    #: Thinking streamed before the answer, one chunk per word (only when
    #: the model thinks, unless ``thinks_anyway``).
    thinking: str = ""
    #: Think even with thinking off (a model that ignores the switch).
    thinks_anyway: bool = False
    #: Sleep this long before each thinking chunk (thinking time limits).
    think_delay: float = 0.0
    #: Raise this after the answer's first word (the server dropped it).
    drop_after_first_word: str | None = None


def call(name: str, arguments: dict[str, Any] | None = None, *, id: str | None = None) -> ToolCall:
    """A tool call for a script."""
    return ToolCall(id=id or f"call_{name}", name=name, arguments=dict(arguments or {}))


@dataclass
class FakeChatModel(ChatModel):
    turns: list[Script] = field(default_factory=list[Script])
    name: str = "fake"
    thinking: bool = False
    supports_thinking: bool = False
    #: Set: :meth:`ping` fails with this message (the model is offline).
    offline: str | None = None
    #: Every request: (messages, tool names, max_tokens).
    requests: list[tuple[list[ChatMessage], list[str], int]] = field(
        default_factory=list[tuple[list[ChatMessage], list[str], int]]
    )

    async def ping(self) -> None:
        if self.offline is not None:
            raise ModelError(self.offline)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        self.requests.append((list(messages), [t.name for t in tools], max_tokens))
        script = self.turns.pop(0) if self.turns else Script(text="done")
        if script.delay:
            await anyio.sleep(script.delay)
        while script.gate is not None and not script.gate.is_set():  # noqa: ASYNC110 (set from the test thread)
            await anyio.sleep(0.01)
        if script.error is not None:
            raise ModelError(script.error)
        thinks = (self.thinking and self.supports_thinking) or script.thinks_anyway
        thought = script.thinking if thinks else ""
        for i, piece in enumerate(thought.split(" ") if thought else []):
            if script.think_delay:
                await anyio.sleep(script.think_delay)
            yield ThinkingDelta(piece if i == 0 else f" {piece}")
        words = script.text.split(" ") if script.text else []
        for i, word in enumerate(words):
            yield word if i == 0 else f" {word}"
            if script.drop_after_first_word is not None:
                raise ModelError(script.drop_after_first_word)
        yield ModelTurn(
            text=script.text, tool_calls=script.calls, finish_reason="stop", reasoning=thought
        )

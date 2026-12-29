"""What every part of a turn shares: its input, its state and its seams."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from stonks.assistant.chat_store import ChatStore
from stonks.assistant.events import ChatEvent
from stonks.assistant.guard import Gate
from stonks.assistant.model import ChatMessage, ChatModel
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.tools import ToolBridge, ToolInfo
from stonks.assistant.turn.types import Emit, ImagesFor, TurnInput, TurnState
from stonks.assistant.turn_time import TurnTime
from stonks.logging import get_logger

#: Every part logs under the loop's name, so a turn's lines stay together.
log = get_logger("stonks.assistant.chat_loop")


@dataclass
class CallBook:
    """The tool calls of the run so far, by their ids."""

    #: How often each call (its tool and arguments) was made.
    seen: dict[str, int] = field(default_factory=dict[str, int])
    #: Which assistant message made each tool call (its tool metas go there).
    parent: dict[str, int] = field(default_factory=dict[str, int])
    #: Each answered call's status (``done`` or ``not_run``).
    status: dict[str, str] = field(default_factory=dict[str, str])
    #: Calls whose TOOL_CALL_START went out while the model streamed.
    named: dict[str, str] = field(default_factory=dict[str, str])
    #: ``(index, total)`` of each call in its step.
    place: dict[str, tuple[int, int]] = field(default_factory=dict[str, tuple[int, int]])


@dataclass
class TurnContext:
    input: TurnInput
    state: TurnState
    store: ChatStore
    model: ChatModel
    bridge: ToolBridge
    cfg: AssistantConfig
    gate: Gate
    send: Emit
    clock: Callable[[], float]
    wall_ms: Callable[[], int]
    time: TurnTime
    context_tokens: int
    images_for: ImagesFor | None = None
    #: Every tool the bridge has, offered or not (set at the start of the run).
    infos: dict[str, ToolInfo] = field(default_factory=dict[str, ToolInfo])
    calls: CallBook = field(default_factory=CallBook)
    #: Notes the next model call reads once (a check's retry).
    next_extra: tuple[ChatMessage, ...] = ()
    #: The skill's steps ran: later calls offer no tools (CHAT-SKILL-9).
    summary_only: bool = False
    #: The past day the person asks about, if any (CHAT-GRND-9).
    asked_on: date | None = None
    started: float = field(init=False)

    def __post_init__(self) -> None:
        self.started = self.clock()

    def emit(self, kind: str, data: dict[str, Any] | None = None) -> None:
        self.send(ChatEvent(kind, data or {}, run_id=self.input.turn_id))  # type: ignore[arg-type]

    def status(self, phase: str, **extra: Any) -> None:
        self.emit("status", {"phase": phase, "startedAt": int(time.time() * 1000), **extra})

    @property
    def max_steps(self) -> int:
        """The step limit of this run: the setting plus what Keep going
        added (CHAT-STREAM-10, CHAT-STREAM-11)."""
        return self.cfg.max_steps + self.input.extra_steps

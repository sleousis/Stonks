"""Shared pieces for the agentic chat unit tests: a migrated state, the
store and event log, a fake bridge and a runtime driven by a fake model.
No network: the model is :class:`FakeChatModel` or a hand-written stream."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio

from stonks.assistant.agui import to_agui
from stonks.assistant.chat_loop import ChatTurn, TurnInput
from stonks.assistant.chat_store import ChatStore
from stonks.assistant.events import ChatEvent
from stonks.assistant.guard import Gate
from stonks.assistant.model import ChatMessage, ChatModel, ModelChunk, ToolSpec
from stonks.assistant.runtime.eventlog import EventLog
from stonks.assistant.runtime.runner import AssistantRuntime, TurnPlan
from stonks.assistant.settings import AssistantConfig
from stonks.assistant.tools import Progress, ToolBridge, ToolInfo, ToolOutcome
from stonks.store.state import SqliteState

OWNER = "usr_alice"
OTHER = "usr_bob"

OBJ = {"type": "object", "properties": {"ticker": {"type": "string"}}}
GUARDED = {
    "type": "object",
    "properties": {"reason": {"type": "string"}, "confirm": {"type": "boolean"}},
    "required": ["reason"],
}
ALERT = {
    "type": "object",
    "properties": {"ticker": {"type": "string"}, "above": {"type": "number"}},
    "required": ["ticker"],
}


class FakeBridge(ToolBridge):
    def __init__(self, *, delay: float = 0.0, write_delay: float = 0.0) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.finished: list[str] = []
        self.delay = delay
        self.write_delay = write_delay
        self.fail_with: dict[str, str] = {}
        self.closed = False
        #: Progress updates a tool reports while it runs (``[(seconds, update)]``).
        self.progress_steps: list[tuple[float, dict[str, Any]]] = []
        #: A result per tool name, instead of the canned one.
        self.content: dict[str, Any] = {}

    async def tools(self) -> list[ToolInfo]:
        return [
            ToolInfo("get_portfolio", "your book", OBJ, True, False, False),
            ToolInfo("get_bars", "prices", OBJ, True, False, False),
            ToolInfo("engage_kill_switch", "stop orders", GUARDED, False, True, True),
            ToolInfo("create_price_alert", "an alert", ALERT, False, False, False),
            ToolInfo("delete_price_alert", "delete an alert", OBJ, False, False, False),
        ]

    async def call(
        self, name: str, arguments: dict[str, Any], progress: Progress | None = None
    ) -> ToolOutcome:
        self.calls.append((name, dict(arguments)))
        for pause, update in self.progress_steps:
            await anyio.sleep(pause)
            if progress is not None:
                progress(update)
        if name in self.fail_with:
            return ToolOutcome(ok=False, error=self.fail_with[name])
        info = {t.name: t for t in await self.tools()}[name]
        delay = self.delay if info.read_only else self.write_delay
        if delay:
            await anyio.sleep(delay)
        self.finished.append(name)
        if name in self.content:
            return ToolOutcome(ok=True, content=self.content[name])
        if name == "create_price_alert":
            return ToolOutcome(ok=True, content={"id": "alr_1", "ticker": arguments.get("ticker")})
        return ToolOutcome(ok=True, content={"tool": name, "cash": 1000})

    async def aclose(self) -> None:
        self.closed = True


@dataclass
class StreamModel(ChatModel):
    """A model whose every call is a list of chunks (with ``("sleep", s)``
    steps), for timing and markup tests."""

    calls: list[list[Any]] = field(default_factory=list[list[Any]])
    requests: list[list[ChatMessage]] = field(default_factory=list[list[ChatMessage]])
    name: str = "stream"

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
        *,
        max_tokens: int,
        temperature: float,
        think: bool = False,
    ) -> AsyncIterator[ModelChunk]:
        self.requests.append(list(messages))
        steps = self.calls.pop(0) if self.calls else []
        for step in steps:
            if isinstance(step, tuple) and step and step[0] == "sleep":
                await anyio.sleep(step[1])
            elif isinstance(step, BaseException):
                raise step
            else:
                yield step


def make_state(tmp_path: Path) -> Callable[[], SqliteState]:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
        for uid in (OWNER, OTHER):
            state.execute(
                "INSERT OR IGNORE INTO users (id, email, display_name, role, status, created_at)"
                " VALUES (?, ?, ?, 'trader', 'active', '2026-12-01T00:00:00+00:00')",
                [uid, f"{uid}@example.test", uid],
            )
    return lambda: SqliteState(path)


def config(**overrides: Any) -> AssistantConfig:
    base: dict[str, Any] = {"base_url": "http://model.test/v1"}
    base.update(overrides)
    return AssistantConfig(**base)


@dataclass
class Harness:
    store: ChatStore
    events: EventLog
    runtime: AssistantRuntime
    bridge: FakeBridge
    cfg: AssistantConfig
    model_box: list[ChatModel]
    gate: Gate

    def conversation(self, owner: str = OWNER, categories: Sequence[str] = ()) -> str:
        conv = self.store.create(owner)
        if categories:
            self.store.update(conv.id, tool_categories_json=json.dumps(list(categories)))
        return conv.id

    def start(
        self,
        conversation_id: str,
        text: str = "hello",
        *,
        owner: str = OWNER,
        kind: str = "message",
        parent_id: int | None = -1,
        extra: dict[str, Any] | None = None,
        refs: Sequence[dict[str, Any]] = (),
        attachments: Sequence[str] = (),
    ) -> tuple[str, int]:
        conv = self.store.conversation(conversation_id)
        assert conv is not None
        parent = conv.active_leaf_id if parent_id == -1 else parent_id
        turn_id = self.store.start_turn(
            conversation_id,
            owner,
            kind=kind,
            user_message_id=None,
            model="fake",
            prompt_version="t",
            thinking=False,
        )
        mid = self.store.add_message(
            conversation_id,
            "user",
            text,
            parent_id=parent,
            turn_id=turn_id,
            context_refs=refs,
            attachments=attachments,
        )
        self.runtime.launch(
            TurnPlan(conversation_id, owner, turn_id, kind, mid, mid, extra=dict(extra or {}))
        )
        return turn_id, mid

    def wire(self, conversation_id: str) -> list[dict[str, Any]]:
        self.events.flush(conversation_id)
        out = self.events.replay(conversation_id, 0)
        assert out is not None
        return out


class PatientRuntime(AssistantRuntime):
    """The runtime, with a longer wait for a turn. On a CI runner one commit
    can wait seconds for the disk, and a wait that gives up early looks like
    a turn that never finished."""

    async def wait(self, turn_id: str, wait_seconds: float = 60.0) -> None:
        await super().wait(turn_id, wait_seconds)


def harness(
    tmp_path: Path,
    model: ChatModel,
    *,
    bridge: FakeBridge | None = None,
    gate: Gate | None = None,
    write_check: Callable[[str, str], str | None] | None = None,
    clock: Callable[[], float] | None = None,
    model_loaded: Callable[[], Awaitable[bool | None]] | None = None,
    turn_kw: dict[str, Any] | None = None,
    input_kw: dict[str, Any] | None = None,
    confirm_details: Callable[[str, dict[str, Any]], dict[str, Any] | None] | None = None,
    **cfg: Any,
) -> Harness:
    factory = make_state(tmp_path)
    store = ChatStore(factory)
    events = EventLog(factory, to_agui)
    the_bridge = bridge or FakeBridge()
    the_cfg = config(**cfg)
    box: list[ChatModel] = [model]
    the_gate = gate or Gate(False, True, None, None)

    async def build(
        plan: TurnPlan, emit: Callable[[ChatEvent], None], slot: Callable[[], Any]
    ) -> tuple[ChatTurn, Callable[[], Awaitable[None]]]:
        conv = store.conversation(plan.conversation_id)
        assert conv is not None
        turn = ChatTurn(
            TurnInput(
                conversation_id=plan.conversation_id,
                owner_id=plan.owner_id,
                turn_id=plan.turn_id,
                kind=plan.kind,
                parent_id=plan.parent_id,
                user_message_id=plan.user_message_id,
                ask_before_change=conv.mode == "ask",
                research_only=conv.research_only or conv.mode == "research",
                allowed_tools=store.allowed_tools(conv.id),
                resume=plan.extra.get("resume"),
                continue_text=plan.extra.get("continue_text"),
                extra_steps=int(plan.extra.get("extra_steps", 0)),
                carried=plan.extra.get("carried"),
                **(input_kw or {}),
                portfolio_id=plan.extra.get("portfolio_id"),
                portfolio_choices=tuple(tuple(p) for p in plan.extra.get("portfolios", ())),
            ),
            store=store,
            model=box[0],
            bridge=the_bridge,
            config=the_cfg,
            gate=the_gate,
            emit=emit,
            slot=slot,
            write_check=write_check,
            model_loaded=model_loaded,
            confirm_details=confirm_details,
            **({"clock": clock} if clock is not None else {}),
            **(turn_kw or {}),
        )
        return turn, the_bridge.aclose

    runtime = PatientRuntime(store, events, builder=build)
    return Harness(store, events, runtime, the_bridge, the_cfg, box, the_gate)


def types(wire: list[dict[str, Any]]) -> list[str]:
    return [w["name"] if w["type"] == "CUSTOM" else w["type"] for w in wire]


def run(fn: Callable[[], Awaitable[Any]]) -> Any:
    return anyio.run(fn)


async def until(check: Callable[[], Any], timeout: float = 10.0) -> None:  # noqa: ASYNC109
    """Wait for ``check()`` instead of a fixed sleep: a loaded CI runner is
    slower than a laptop, so a fixed sleep before Stop races the turn."""
    with anyio.fail_after(timeout):
        while not check():  # noqa: ASYNC110 - polls stored state, there is no event
            await anyio.sleep(0.02)

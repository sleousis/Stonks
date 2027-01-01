"""One model call: streamed, bounded in time, with its notices."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import anyio

from stonks.assistant import catalog
from stonks.assistant.context import IMAGE_TOKENS, message_tokens, tools_tokens
from stonks.assistant.errors import ModelTimeout
from stonks.assistant.markup import StreamSplitter, parse_tool_block
from stonks.assistant.model import (
    ChatMessage,
    ModelError,
    ModelTurn,
    ReasoningDelta,
    ToolCall,
    ToolCallDelta,
    ToolSpec,
)
from stonks.assistant.turn.context import TurnContext, log
from stonks.assistant.turn.prompt import PromptBuilder
from stonks.assistant.turn.repeats import cut_repeat, repeats
from stonks.assistant.turn.types import PAUSED_UPDATE, ModelLoaded, SlotFactory, TurnDeadline
from stonks.assistant.turn.usage import LiveUsage
from stonks.assistant.turn.words import MARKUP_RETRY
from stonks.assistant.turn.writer import AnswerWriter

IDLE_NOTICE_SECONDS = 10.0
#: No first byte after this long: ask the server whether the model is loaded.
COLD_CHECK_SECONDS = 1.5


class ModelCalls:
    """Calls the model and streams what it says."""

    def __init__(
        self,
        ctx: TurnContext,
        *,
        usage: LiveUsage,
        writer: AnswerWriter,
        prompt: PromptBuilder,
        slot: SlotFactory,
        pause_due: Callable[[], bool],
        model_loaded: ModelLoaded | None,
    ) -> None:
        self.ctx = ctx
        self._usage = usage
        self._writer = writer
        self._prompt = prompt
        self._slot = slot
        self._pause_due = pause_due
        self._model_loaded = model_loaded

    async def call(
        self, specs: list[ToolSpec], extra: Sequence[ChatMessage] = (), *, last: bool = False
    ) -> ModelTurn | None:
        """One model call, streamed. None when the turn ended (length,
        repetition, empty reasoning): ``state.ending`` says why.
        :class:`TurnDeadline` when its time ran out: the ``last`` call and an
        answer being written have until the turn's deadline, any other call
        until the time for work is over. The last call never thinks, so its
        time and tokens go to the text."""
        thinking = self.ctx.input.thinking and not last
        messages = self._prompt.messages(specs, extra, thinking=thinking)
        # text only: servers count images very differently (CHAT-MEM-8)
        estimated = tools_tokens(specs) + sum(
            message_tokens(m) - IMAGE_TOKENS * len(m.images) for m in messages
        )
        self.ctx.state.model_calls += 1
        max_tokens = self.ctx.cfg.max_tokens + (self.ctx.cfg.reasoning_budget if thinking else 0)
        splitter = StreamSplitter()
        turn: ModelTurn | None = None
        repeated = False
        answering = last
        asked_at = self.ctx.clock()
        async with self._slot():
            self.ctx.time.exclude(self.ctx.clock() - asked_at)  # somebody else's answer, or a load
            # Every tool call so far has its answer stored and the model has
            # not started: the one point where a turn can stop and go on
            # later without doing anything twice. A call with a one-time
            # note (a retry, the last summary) finishes instead.
            if not extra and self._pause_due():
                self.ctx.state.model_calls -= 1
                self.ctx.state.ending = PAUSED_UPDATE
                return None
            # the phase follows what really arrives (thinking, a tool, text)
            self.ctx.status("queued", ahead=0)
            self._usage.begin()
            stream = self.ctx.model.stream(
                messages,
                specs,
                max_tokens=max_tokens,
                temperature=self.ctx.cfg.profile(thinking).temperature,
                think=thinking,
            ).__aiter__()
            try:
                first = True
                while True:
                    chunk = await self._next(stream, first=first, answering=answering)
                    if chunk is None:
                        break
                    first = False
                    self.ctx.time.start()
                    if isinstance(chunk, ModelTurn):
                        turn = chunk
                        continue
                    if self.ctx.state.first_token_at is None:
                        self.ctx.state.first_token_at = self.ctx.clock()
                    if isinstance(chunk, ToolCallDelta):
                        answering = last
                        if specs:
                            self._early_call(chunk)
                        continue
                    if isinstance(chunk, ReasoningDelta):
                        self._writer.reasoning(chunk.text)
                        self._usage.count(len(chunk.text))
                        continue
                    self._usage.count(len(chunk))
                    for piece in splitter.feed(chunk):
                        if piece.kind == "text":
                            self._answer(piece.text)
                            answering = True
                        elif piece.kind == "reasoning":
                            self._writer.reasoning(piece.text)
                    if repeats(self.ctx.state.text):
                        repeated = True
                        break
            finally:
                self._usage.in_call = False
                aclose = getattr(stream, "aclose", None)
                if aclose is not None:
                    with anyio.CancelScope(shield=True), anyio.move_on_after(1.0):
                        await aclose()
        if not repeated:
            for piece in splitter.end():
                if piece.kind == "text":
                    self._answer(piece.text)
                elif piece.kind == "reasoning":
                    self._writer.reasoning(piece.text)
        self._writer.close_reasoning()
        if turn is not None:
            self._usage.account(turn)
            if turn.reasoning and not self.ctx.state.reasoning:
                self._writer.reasoning(turn.reasoning)
                self._writer.close_reasoning()
            self._usage.exact(turn)
            self._usage.check_truncated(turn.prompt_tokens, estimated)
        if repeated:
            self.ctx.state.text = cut_repeat(self.ctx.state.text)
            self._writer.close_text(status="complete")
            self.ctx.state.ending = "repetition_stopped"
            return None
        if turn is None:
            raise ModelError("the model sent no answer")
        calls = list(turn.tool_calls)
        if splitter.blocks:
            # tool calls written as text: real calls when complete and offered
            offered = {s.name for s in specs}
            for i, block in enumerate(splitter.blocks):
                parsed = parse_tool_block(block)
                if parsed is not None and parsed[0] in offered:
                    calls.append(
                        ToolCall(f"call_m{self.ctx.state.model_calls}_{i}", parsed[0], parsed[1])
                    )
            if not calls and not self.ctx.state.text.strip() and not extra:
                # markup only, nothing usable: one retry with a correction
                return await self.call(specs, (ChatMessage("user", MARKUP_RETRY),))
        return ModelTurn(
            text=self.ctx.state.text if self.ctx.state.text_message_id is not None else "",
            tool_calls=tuple(calls),
            finish_reason=turn.finish_reason,
            prompt_tokens=turn.prompt_tokens,
            completion_tokens=turn.completion_tokens,
            reasoning=self.ctx.state.reasoning,
        )

    def _answer(self, text: str) -> None:
        if self.ctx.state.first_answer_seconds is None and text.strip():
            self.ctx.state.first_answer_seconds = round(self.ctx.time.worked(), 2)
        self._writer.text(text)

    async def _next(self, stream: Any, *, first: bool, answering: bool) -> Any:
        """The next chunk, inside the first-byte, idle and turn deadlines."""
        cfg = self.ctx.cfg
        limit = cfg.first_byte_timeout_seconds if first else cfg.idle_timeout_seconds
        code = "model_first_byte_timeout" if first else "model_idle_timeout"
        remaining = self.ctx.time.left() if answering else self.ctx.time.work_left()
        if remaining is not None and remaining <= 0:
            raise TurnDeadline()
        bound = limit if remaining is None else min(limit, remaining)
        result: list[Any] = []
        failure: list[BaseException] = []
        # One read of the stream, never cut short until the deadline: a
        # cancelled ``__anext__`` closes the model's generator. The notices
        # (a cold start, a quiet stream) run beside it.
        async with anyio.create_task_group() as tg:
            tg.start_soon(self._watch_wait, first)
            with anyio.move_on_after(bound):
                try:
                    result.append(await stream.__anext__())
                except StopAsyncIteration:
                    result.append(None)
                except Exception as exc:
                    failure.append(exc)
            tg.cancel_scope.cancel()
        if failure:
            raise failure[0]
        if result:
            return result[0]
        if remaining is not None and remaining <= limit:
            raise TurnDeadline()
        raise ModelTimeout(code, limit)

    async def _watch_wait(self, first: bool) -> None:
        """While a read waits: a cold check after 1.5 s before the first
        byte, or the idle notice once the stream goes quiet."""
        started = self.ctx.clock()
        if first:
            if self._model_loaded is None:
                return
            await anyio.sleep(COLD_CHECK_SECONDS)
            await self._cold_check()
            return
        await anyio.sleep(IDLE_NOTICE_SECONDS)
        self.ctx.status("idle_wait", sinceMs=int((self.ctx.clock() - started) * 1000))

    async def _cold_check(self) -> None:
        """No first byte yet: when the server says the model is not in
        memory, the status line says it loads (a cold start)."""
        if self._model_loaded is None:
            return
        try:
            with anyio.move_on_after(2.0):
                loaded = await self._model_loaded()
                if loaded is False:
                    self.ctx.status("loading_model", model=self.ctx.model.name)
        except Exception as exc:  # a failed probe changes nothing
            log.debug("assistant.cold_check_failed", error=type(exc).__name__)

    def _early_call(self, delta: ToolCallDelta) -> None:
        """The stream named a call: show it now (TOOL_CALL_START); its
        arguments follow when the model's turn is complete."""
        if delta.name in catalog.HIDDEN_TOOLS or delta.id in self.ctx.calls.named:
            return
        self._writer.close_reasoning()
        parent = self._writer.ensure_message()
        self.ctx.calls.named[delta.id] = delta.name
        self._writer.tools_part()
        self.ctx.emit(
            "tool_call_start",
            {"toolCallId": delta.id, "toolCallName": delta.name, "parentMessageId": parent},
        )

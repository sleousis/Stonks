"""The answer as it is written: text, reasoning and the message they sit on."""

from __future__ import annotations

from stonks.assistant.turn.context import TurnContext
from stonks.assistant.turn.usage import LiveUsage


class AnswerWriter:
    """Streams text and reasoning, and keeps them on the step's message."""

    def __init__(self, ctx: TurnContext, *, usage: LiveUsage) -> None:
        self.ctx = ctx
        self._usage = usage

    def ensure_message(self) -> int:
        if self.ctx.state.step_message_id is None:
            mid = self.ctx.store.add_message(
                self.ctx.input.conversation_id,
                "assistant",
                "",
                parent_id=self.ctx.state.leaf_id,
                turn_id=self.ctx.input.turn_id,
                status="streaming",
            )
            self.ctx.state.step_message_id = mid
            self.ctx.state.leaf_id = mid
        return self.ctx.state.step_message_id

    def text(self, delta: str) -> None:
        if not delta:
            return
        mid = self.ensure_message()
        if not self.ctx.state.text_open:
            self.close_reasoning()
            self.ctx.state.text_open = True
            self.ctx.state.text_message_id = mid
            self.ctx.state.parts += 1
            self.ctx.state.last_part = "text"
            self.ctx.emit("text_start", {"messageId": mid})
        self._usage.phase("writing")
        self.ctx.state.text += delta
        self.ctx.emit("text_delta", {"messageId": mid, "delta": delta})

    def reasoning(self, delta: str) -> None:
        if not delta:
            return
        mid = self.ensure_message()
        s = self.ctx.state
        if not s.reasoning_open:
            s.reasoning_open = True
            s.reasoning_started = self.ctx.clock()
            s.segment = s.next_segment
            s.next_segment += 1
            s.segment_from = len(s.reasoning)
            s.segment_after = s.parts - 1
            self.ctx.emit("reasoning_start", {"messageId": mid, "segment": s.segment})
        self._usage.phase("thinking")
        s.reasoning += delta
        self.ctx.emit("reasoning_delta", {"messageId": mid, "delta": delta})

    def close_reasoning(self) -> None:
        """End the open reasoning segment: kept on the message with its
        duration and the part it follows, then a REASONING_END."""
        s = self.ctx.state
        if s.reasoning_open and s.step_message_id is not None:
            s.reasoning_open = False
            ms = int((self.ctx.clock() - (s.reasoning_started or self.ctx.clock())) * 1000)
            stored = self.ctx.store.message(s.step_message_id)
            total = ms + ((stored.reasoning_ms or 0) if stored is not None else 0)
            segment = {
                "segment": s.segment,
                "text": s.reasoning[s.segment_from :],
                "durationMs": ms,
                "afterPartIndex": s.segment_after,
            }
            self.ctx.store.update_message(
                s.step_message_id,
                reasoning=s.reasoning,
                reasoning_ms=total,
                meta={"reasoningSegments": [segment]},
            )
            self.ctx.emit(
                "reasoning_end",
                {"messageId": s.step_message_id, "segment": s.segment, "durationMs": ms},
            )

    def close_text(self, *, status: str) -> None:
        s = self.ctx.state
        if s.step_message_id is not None:
            self.ctx.store.update_message(s.step_message_id, content=s.text, status=status)
        if s.text_open and s.text_message_id is not None:
            s.text_open = False
            self.ctx.emit("text_end", {"messageId": s.text_message_id})

    def new_step(self) -> None:
        self.ctx.state.step_message_id = None
        self.ctx.state.text = ""
        self.ctx.state.reasoning = ""

    def tools_part(self) -> None:
        if self.ctx.state.last_part != "tools":
            self.ctx.state.parts += 1
            self.ctx.state.last_part = "tools"

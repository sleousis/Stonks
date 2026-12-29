"""What one model call is sent."""

from __future__ import annotations

from collections.abc import Sequence

from stonks.assistant import last_answer
from stonks.assistant.context import estimate_tokens, fit_history, tools_tokens
from stonks.assistant.model import ChatMessage, ToolSpec
from stonks.assistant.prompt import chat_system_prompt
from stonks.assistant.turn.context import TurnContext
from stonks.assistant.turn.history import by_turn, history_messages
from stonks.assistant.turn.words import SUMMARY_LATER_NOTE, SUMMARY_NOTE


class PromptBuilder:
    """Builds the messages of a model call inside the context's room."""

    def __init__(self, ctx: TurnContext, *, extra: str, tail: str, vision: bool) -> None:
        self.ctx = ctx
        self._extra = extra
        self._tail = tail
        self._vision = vision

    def messages(
        self, specs: Sequence[ToolSpec], extra: Sequence[ChatMessage], *, thinking: bool
    ) -> list[ChatMessage]:
        system = chat_system_prompt(self._extra)
        path = self.ctx.store.path(self.ctx.input.conversation_id, self.ctx.state.leaf_id)
        summary = self.ctx.store.summary_range_for(
            self.ctx.input.conversation_id, [m.id for m in path]
        )
        if summary is not None:
            # summarised turns: the summary goes in their place, the originals stay stored
            first, last, text = summary
            ids = [m.id for m in path]
            if first is None:
                path = path[ids.index(last) + 1 :]
                system += SUMMARY_NOTE + text
            else:
                path = path[: ids.index(first)] + path[ids.index(last) + 1 :]
                system += SUMMARY_LATER_NOTE + text
        if self._tail.strip():
            # last: the bytes before it stay the same from turn to turn, so the
            # model server reuses its prompt cache (CHAT-PERF-13)
            system = system.rstrip("\n") + "\n" + self._tail.strip() + "\n"
        turns = by_turn(
            history_messages(
                path,
                vision=self._vision,
                images_for=self.ctx.images_for,
                current_user=self.ctx.input.user_message_id,
            )
        )
        notes = [ChatMessage("system", n) for n in self.ctx.input.notes]
        if self.ctx.input.continue_text:
            # the cut answer is usually the path's leaf already: send it once (CHAT-STREAM-8)
            last = turns[-1][-1] if turns and turns[-1] else None
            if (
                last is None
                or last.role != "assistant"
                or last.content != self.ctx.input.continue_text
            ):
                notes.append(ChatMessage("assistant", self.ctx.input.continue_text))
            notes.append(ChatMessage("user", "Continue exactly where you stopped."))
        elif self.ctx.input.kind == "keep_going" and self.ctx.state.model_calls == 0:
            notes.append(ChatMessage("user", last_answer.KEEP_GOING))
        fixed = estimate_tokens(system) + tools_tokens(specs)
        reserve = self.ctx.cfg.reserve_tokens(thinking)
        history, dropped = fit_history(
            fixed, turns, context_tokens=self.ctx.context_tokens, reserve_tokens=reserve
        )
        if dropped and dropped != self.ctx.state.context_dropped:
            self.ctx.state.context_dropped = dropped
            first_kept = next((m for m in history if m.role == "user"), None)
            self.ctx.emit(
                "notice",
                {"kind": "context_dropped", "data": {"turns": dropped, "kept": bool(first_kept)}},
            )
        return [ChatMessage("system", system), *history, *notes, *extra]

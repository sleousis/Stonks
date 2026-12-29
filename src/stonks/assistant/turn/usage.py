"""The live phase and the counts of a turn's model calls."""

from __future__ import annotations

import math
from typing import Any

from stonks.assistant.context import truncated_prompt
from stonks.assistant.model import ModelTurn
from stonks.assistant.turn.context import TurnContext, log

#: Live usage and tool progress go out at most this often.
USAGE_EVERY_SECONDS = 1.0
#: Characters per token for the live estimate (the exact count comes at the end).
CHARS_PER_TOKEN = 4


class LiveUsage:
    """What the console shows while a model call runs, and what the turn used."""

    def __init__(self, ctx: TurnContext) -> None:
        self.ctx = ctx
        self.in_call = False
        self._phase_sent: str | None = None
        self._chars = 0
        self._first_at: float | None = None
        self._sent_at: float | None = None

    def begin(self) -> None:
        self.in_call = True
        self._phase_sent = None
        self._chars = 0
        self._first_at = None
        self._sent_at = None

    def phase(self, phase: str) -> None:
        """The status the first delta of a kind sets, once per model call."""
        if self.in_call and self._phase_sent != phase:
            self._phase_sent = phase
            self.ctx.status(phase, step=self.ctx.state.steps, maxSteps=self.ctx.max_steps)

    def count(self, chars: int) -> None:
        """Count streamed characters; at most once a second, an estimate."""
        now = self.ctx.clock()
        if self._first_at is None:
            self._first_at = now
        self._chars += chars
        if self._sent_at is not None and now - self._sent_at < USAGE_EVERY_SECONDS:
            return
        self._sent_at = now
        tokens = math.ceil(self._chars / CHARS_PER_TOKEN)
        span = now - self._first_at
        self._send(
            completion=self.ctx.state.completion_tokens + tokens,
            tps=round(tokens / span, 1) if span > 0 else None,
            estimated=True,
        )

    def account(self, turn: ModelTurn) -> None:
        s = self.ctx.state
        s.prompt_tokens += turn.prompt_tokens or 0
        s.completion_tokens += turn.completion_tokens or 0
        if turn.load_ms is not None and s.load_ms is None:
            s.load_ms = turn.load_ms
        s.eval_ms += turn.eval_ms or 0
        if turn.model_digest:
            s.model_digest = turn.model_digest

    def exact(self, turn: ModelTurn) -> None:
        """The model's own counts at the done line (``estimated: false``)."""
        if turn.completion_tokens is None and turn.prompt_tokens is None:
            return
        if turn.prompt_tokens:
            self.ctx.state.last_prompt_tokens = turn.prompt_tokens
        s = self.ctx.state
        tps = (
            round(s.completion_tokens / (s.eval_ms / 1000), 1)
            if s.eval_ms and s.completion_tokens
            else None
        )
        self._send(completion=s.completion_tokens, tps=tps, estimated=False)

    def _send(self, *, completion: int, tps: float | None, estimated: bool) -> None:
        value: dict[str, Any] = {
            "runId": self.ctx.input.turn_id,
            "completionTokens": completion,
            "tokensPerSecond": tps,
            "elapsedMs": int((self.ctx.clock() - self.ctx.started) * 1000),
            "estimated": estimated,
        }
        if self.ctx.state.last_prompt_tokens and self.ctx.context_tokens:
            value["contextPct"] = round(
                min(100.0, 100.0 * self.ctx.state.last_prompt_tokens / self.ctx.context_tokens), 1
            )
        self.ctx.state.usage = value
        self.ctx.emit("usage", value)

    def of_run(self) -> dict[str, Any]:
        """What the turn used, for RUN_FINISHED and RUN_ERROR."""
        s = self.ctx.state
        return {
            "promptTokens": s.prompt_tokens or None,
            "completionTokens": s.completion_tokens or None,
            "tokensPerSecond": (
                round(s.completion_tokens / (s.eval_ms / 1000), 2)
                if s.eval_ms and s.completion_tokens
                else None
            ),
            "loadMs": s.load_ms,
            "elapsedMs": int((self.ctx.clock() - self.ctx.started) * 1000),
            "modelCalls": s.model_calls,
            "toolMs": s.tool_ms,
            "toolSteps": s.tool_steps,
        }

    def check_truncated(self, reported: int | None, estimated: int) -> None:
        """CHAT-MEM-8: the server's prompt count against the estimate; a cut
        prompt flags the turn once and the console says so."""
        if self.ctx.state.context_truncated or not truncated_prompt(
            reported=reported, estimated=estimated, context_tokens=self.ctx.context_tokens
        ):
            return
        self.ctx.state.context_truncated = True
        log.warning(
            "assistant.context_truncated",
            turn_id=self.ctx.input.turn_id,
            reported=reported,
            estimated=estimated,
        )
        self.ctx.emit("notice", {"kind": "context_truncated", "data": {}})

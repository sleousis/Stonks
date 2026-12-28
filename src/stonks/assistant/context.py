"""Context budget and prompt assembly (design section 6.7).

- :func:`estimate_tokens`: a cheap estimate (characters / 3.6), calibrated
  per model by the ratio the server reports.
- :func:`shorten`: a long tool result shortened by structure: lists keep
  their first rows plus ``{"truncated": true, "total": n, "shown": k}``,
  long strings keep their start; the JSON stays valid (CHAT-MEM-4).
- :func:`fit_history`: whole turns dropped oldest first until the prompt
  fits 80% of the context window (CHAT-MEM-3). A newest turn that cannot
  fit on its own raises :class:`ContextOverflow` instead (CHAT-MEM-2).
- :func:`effective_context`: the window a request gets (CHAT-MEM-1).
- :func:`summary_due`: past 70% of the budget, a summary starts (CHAT-MEM-6).
- :func:`truncated_prompt`: the server read fewer tokens than were sent
  (CHAT-MEM-8).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from stonks.assistant.model import ChatMessage, ModelError, ToolSpec

CHARS_PER_TOKEN = 3.6
#: An image costs about as much as a short page of text.
IMAGE_TOKENS = 800
LIST_ROWS = 20
STRING_CHARS = 2000
#: The prompt may use this share of the context; the rest is for the answer.
PROMPT_SHARE = 0.8
#: Past this share of the prompt budget, older turns are summarised.
SUMMARY_SHARE = 0.7
#: A reported prompt under this share of the estimate was cut by the server.
TRUNCATED_SHARE = 0.5


class ContextOverflow(ModelError):
    """The newest message with the fixed prompt and the answer reserve does
    not fit the loaded context, so the turn is refused, never sent."""

    def __init__(self, needed: int, budget: int) -> None:
        super().__init__(f"the prompt needs about {needed} tokens, the budget is {budget}")
        self.needed = needed
        self.budget = budget


def effective_context(num_ctx: int, model_window: int | None) -> int:
    """The context a chat request gets: the ``num_ctx`` it sends, at most the
    model's own window. The window of an earlier load does not count: Ollama
    loads the model again when a request asks for another one."""
    if model_window is None or model_window <= 0:
        return num_ctx
    return min(num_ctx, model_window)


def prompt_budget(context_tokens: int, reserve_tokens: int) -> int:
    """Tokens the prompt may use: at most 80% of the context, and the
    answer reserve always fits after it."""
    return min(int(context_tokens * PROMPT_SHARE), context_tokens - reserve_tokens)


def summary_due(prompt_tokens: int, context_tokens: int, reserve_tokens: int) -> bool:
    """Whether the last prompt passed 70% of the budget."""
    budget = prompt_budget(context_tokens, reserve_tokens)
    return prompt_tokens > 0 and budget > 0 and prompt_tokens > budget * SUMMARY_SHARE


def truncated_prompt(*, reported: int | None, estimated: int, context_tokens: int) -> bool:
    """Whether the server cut the prompt: it read far fewer tokens than the
    estimate, or it filled its whole window."""
    if not reported:
        return False
    if reported >= context_tokens:
        return True
    return reported < estimated * TRUNCATED_SHARE


def estimate_tokens(text: str, ratio: float = 1.0) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN * ratio)


def message_tokens(message: ChatMessage, ratio: float = 1.0) -> int:
    calls = "".join(
        json.dumps({"n": c.name, "a": c.arguments}, default=str) for c in message.tool_calls
    )
    return estimate_tokens(message.content + calls, ratio) + 4 + IMAGE_TOKENS * len(message.images)


def tools_tokens(tools: Sequence[ToolSpec], ratio: float = 1.0) -> int:
    return sum(
        estimate_tokens(t.name + t.description + json.dumps(t.parameters), ratio) + 8 for t in tools
    )


@dataclass(frozen=True)
class Shortened:
    text: str
    shown_chars: int
    total_chars: int
    #: Lists that were cut, by JSON path ("rows", "items[0].lots").
    truncated_lists: tuple[str, ...]

    @property
    def trimmed(self) -> bool:
        return self.shown_chars < self.total_chars


def _dumps(value: Any) -> str:
    return json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))


def _cut(value: Any, rows: int, chars: int, path: str, cut: list[str]) -> Any:
    if isinstance(value, str):
        if len(value) > chars:
            return value[:chars] + f"...[{len(value) - chars} more characters]"
        return value
    if isinstance(value, list):
        items: list[Any] = list(value)  # pyright: ignore[reportUnknownArgumentType]
        kept = [_cut(v, rows, chars, f"{path}[{i}]", cut) for i, v in enumerate(items[:rows])]
        if len(items) > rows:
            cut.append(path or "$")
            kept.append({"truncated": True, "total": len(items), "shown": rows})
        return kept
    if isinstance(value, dict):
        return {
            k: _cut(v, rows, chars, f"{path}.{k}" if path else str(k), cut)
            for k, v in value.items()  # pyright: ignore[reportUnknownVariableType]
        }
    return value


def shorten(value: Any, max_chars: int) -> Shortened:
    """``value`` as JSON within ``max_chars``, shortened by structure."""
    full = _dumps(value)
    if len(full) <= max_chars:
        return Shortened(full, len(full), len(full), ())
    rows, chars = LIST_ROWS, STRING_CHARS
    while True:
        cut: list[str] = []
        text = _dumps(_cut(value, rows, chars, "", cut))
        if len(text) <= max_chars or (rows <= 1 and chars <= 80):
            break
        rows = max(1, rows // 2)
        chars = max(80, chars // 2)
    if len(text) > max_chars:
        # still too long (very wide rows): keep valid JSON with a marker
        text = _dumps({"truncated": True, "total_chars": len(full), "head": full[: max_chars // 2]})
        cut = ["$"]
    return Shortened(text, len(text), len(full), tuple(cut))


def fit_history(
    fixed_tokens: int,
    turns: Sequence[Sequence[ChatMessage]],
    *,
    context_tokens: int,
    reserve_tokens: int,
    ratio: float = 1.0,
) -> tuple[list[ChatMessage], int]:
    """The newest whole turns that fit; ``(messages, turns dropped)``.

    The prompt never passes 80% of the context, and the rest must hold the
    answer reserve. The newest turn (the new message) always stays, and
    when it cannot fit with the fixed part, :class:`ContextOverflow`."""
    total = prompt_budget(context_tokens, reserve_tokens)
    budget = total - fixed_tokens
    kept: list[Sequence[ChatMessage]] = []
    used = 0
    for i, turn in enumerate(reversed(turns)):
        cost = sum(message_tokens(m, ratio) for m in turn)
        if i == 0 and cost > budget:
            raise ContextOverflow(fixed_tokens + cost, total)
        if i > 0 and used + cost > budget:
            break
        kept.append(turn)
        used += cost
    dropped = len(turns) - len(kept)
    out: list[ChatMessage] = []
    for turn in reversed(kept):
        out.extend(turn)
    return out, dropped

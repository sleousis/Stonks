"""Summaries of older turns, to free context (design 6.7, CHAT-MEM-5).

The oldest half of the active path is summarised by the model (no tools,
the lowest priority after titles), stored against the leaf, and sent in
place of those messages on later turns. The original messages stay in the
conversation and in search; only the prompt changes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import anyio

from stonks.assistant.chat_store import ChatStore
from stonks.assistant.model import ChatMessage, ChatModel, ModelTurn

PROMPT = (
    "Summarise this earlier part of a conversation between a person and a research assistant "
    "for a trading system, in at most 200 words of plain English. Keep every figure with its "
    "source tool and date, the person's stated goals and any open questions. No advice."
)
#: Summaries need at least this many messages to be worth it.
MIN_MESSAGES = 6
TIMEOUT_SECONDS = 120.0


def transcript(messages: list[Any]) -> str:
    lines = []
    for m in messages:
        if m.role in ("user", "assistant") and m.content.strip():
            lines.append(f"{m.role}: {m.content.strip()}")
    return "\n\n".join(lines)


class SummaryRangeError(ValueError):
    """The message to summarise from or up to is not on the active path."""


async def summarize(
    store: ChatStore,
    model: ChatModel,
    conversation_id: str,
    *,
    slot: Callable[[], Any],
    max_tokens: int = 600,
    from_message_id: int | None = None,
    upto_message_id: int | None = None,
    note: str | None = None,
) -> tuple[int, str] | None:
    """Summarise part of the active path; ``(last id, text)`` or None when
    there is too little to summarise.

    With neither id: the oldest half. ``upto_message_id`` (Rewind's
    "Summarize up to here"): everything before that message.
    ``from_message_id`` ("Summarize from here"): that message and every
    later one, while the start stays as it was. ``note`` is the person's
    wish for the summary."""
    conv = store.conversation(conversation_id)
    if conv is None:
        return None
    path = store.path(conversation_id, conv.active_leaf_id)
    ids = [m.id for m in path]
    first: int | None = None
    if from_message_id is not None:
        if from_message_id not in ids:
            raise SummaryRangeError("that message is not on this branch")
        older = path[ids.index(from_message_id) :]
        if not older:
            return None
        first = older[0].id
    else:
        if upto_message_id is not None:
            if upto_message_id not in ids:
                raise SummaryRangeError("that message is not on this branch")
            cut = ids.index(upto_message_id)
        else:
            if len(path) < MIN_MESSAGES:
                return None
            cut = len(path) // 2
        # end on an assistant message, so no tool call is cut from its result
        while cut > 0 and path[cut - 1].role != "assistant":
            cut -= 1
        if cut < 2:
            return None
        older = path[:cut]
    known = store.summary_for(conversation_id, [m.id for m in older]) if first is None else None
    text_in = transcript(older)
    if known is not None:
        text_in = f"Earlier summary:\n{known[1]}\n\n{text_in}"
    prompt = PROMPT
    if note and note.strip():
        prompt += "\nThe person asked for this in the summary: " + " ".join(note.split())[:300]
    messages = [ChatMessage("system", prompt), ChatMessage("user", text_in[-60_000:])]
    parts: list[str] = []
    with anyio.fail_after(TIMEOUT_SECONDS):
        async with slot():
            async for chunk in model.stream(messages, [], max_tokens=max_tokens, temperature=0.2):
                if isinstance(chunk, str):
                    parts.append(chunk)
                elif isinstance(chunk, ModelTurn) and not parts:
                    parts.append(chunk.text)
    text = "".join(parts).strip()
    if not text:
        return None
    last = older[-1].id
    store.save_summary(
        conversation_id, conv.active_leaf_id or last, last, text, first_message_id=first
    )
    return last, text

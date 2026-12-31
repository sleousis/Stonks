"""Summaries of older turns, to free context (design 6.7, CHAT-MEM-5).

The older part of the active path is summarised by the model (no tools,
the lowest priority after titles), stored against the leaf, and sent in
place of those messages on later turns. The original messages stay in the
conversation and in search; only the prompt changes.

A later summary builds on the one in force: it reads that text and only the
messages after it. Text too long for one call is summarised in parts, each
on top of the one before, so the start of a long chat is never left out.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, cast

import anyio

from stonks.assistant.chat_store import ChatStore, MessageRow
from stonks.assistant.context import CHARS_PER_TOKEN, message_tokens
from stonks.assistant.model import ChatMessage, ChatModel, ModelTurn, Role

PROMPT = (
    "Summarise this earlier part of a conversation between a person and a research assistant "
    "for a trading system, in at most 200 words of plain English. Keep every figure with its "
    "source tool and date, the person's stated goals and any open questions. No advice. When an "
    "earlier summary comes first, carry its facts over."
)
#: Summaries need at least this many messages to be worth it.
MIN_MESSAGES = 6
TIMEOUT_SECONDS = 120.0
#: The most conversation text one call reads. The rest goes in further parts.
PART_CHARS = 60_000
#: The least one part holds, however small the model's window is.
MIN_PART_CHARS = 4_000


def transcript(messages: Sequence[MessageRow]) -> str:
    lines = []
    for m in messages:
        if m.role in ("user", "assistant") and m.content.strip():
            lines.append(f"{m.role}: {m.content.strip()}")
    return "\n\n".join(lines)


def _parts(text: str, chars: int) -> list[str]:
    """The text in pieces of at most ``chars``, cut between messages where
    that is possible."""
    out: list[str] = []
    while len(text) > chars:
        at = text.rfind("\n\n", 1, chars)
        at = at if at > 0 else chars
        out.append(text[:at])
        text = text[at:].lstrip("\n")
    return [*out, text]


def _part_chars(context_tokens: int | None, max_tokens: int) -> int:
    """What fits one call beside the earlier summary, the prompt and the
    answer. Half the window leaves room for text that takes more tokens
    than the estimate says (Greek does)."""
    if context_tokens is None:
        return PART_CHARS
    room = int((context_tokens - 2 * max_tokens) * CHARS_PER_TOKEN / 2)
    return min(PART_CHARS, max(MIN_PART_CHARS, room))


def _settled(path: Sequence[MessageRow], cut: int) -> int:
    """The nearest cut at or before ``cut`` that follows a finished answer,
    so no tool call is parted from its result."""
    while cut > 0 and (path[cut - 1].role != "assistant" or path[cut - 1].tool_calls):
        cut -= 1
    return cut


def _older_half(
    path: Sequence[MessageRow], known: tuple[int | None, int, str] | None, min_tokens: int | None
) -> int:
    """How many messages to summarise so the rest weighs about half of what
    the prompt sends now, by tokens. 0 when there is nothing worth a call:
    with ``min_tokens`` (an automatic summary) the new part must free that
    much, else one would run after every answer. The newest question and its
    answer always stay."""
    ids = [m.id for m in path]
    weight = [
        message_tokens(ChatMessage(cast(Role, m.role), m.content, tool_calls=m.tool_calls))
        for m in path
    ]
    covered = 0
    if known is not None:
        first, last, _text = known
        covered = ids.index(last) + 1
        start = 0 if first is None else ids.index(first)
        weight[start:covered] = [0] * (covered - start)
    cut, kept = len(path), 0
    while cut > 0 and kept + weight[cut - 1] <= sum(weight) / 2:
        cut -= 1
        kept += weight[cut]
    newest = max((i for i, m in enumerate(path) if m.role == "user"), default=0)
    cut = _settled(path, min(max(cut, covered), newest))
    freed = sum(weight[:cut])
    if cut < covered or not freed:
        return 0
    files = any(m.attachments and w for m, w in zip(path[:cut], weight, strict=False))
    if min_tokens is not None and freed < min_tokens and not files:
        return 0  # an attached file weighs more than its message says
    return cut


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
    context_tokens: int | None = None,
    min_tokens: int | None = None,
) -> tuple[int, str] | None:
    """Summarise part of the active path; ``(last id, text)`` or None when
    there is too little to summarise.

    With neither id: the older half, by tokens (:func:`_older_half`, which
    reads ``min_tokens``). ``upto_message_id`` (Rewind's
    "Summarize up to here"): everything before that message.
    ``from_message_id`` ("Summarize from here"): that message and every
    later one, while the start stays as it was. ``note`` is the person's
    wish for the summary. ``context_tokens`` is the model's window."""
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
            cut = _settled(path, ids.index(upto_message_id))
        else:
            if len(path) < MIN_MESSAGES:
                return None
            cut = _older_half(path, store.summary_range_for(conversation_id, ids), min_tokens)
        if cut < 2:
            return None
        older = path[:cut]
    # what these messages already have of a summary is not read again
    known = store.summary_range_for(conversation_id, [m.id for m in older])
    if known is None or first is not None:
        text_in = transcript(older)
    else:
        start, end, text = known
        rest = transcript(older[ids.index(end) + 1 :])
        if start is None:
            text_in = f"Earlier summary:\n{text}\n\n{rest}"
        else:
            text_in = "\n\n".join(
                [transcript(older[: ids.index(start)]), f"Summary of what came next:\n{text}", rest]
            )
    prompt = PROMPT
    if note and note.strip():
        prompt += "\nThe person asked for this in the summary: " + " ".join(note.split())[:300]
    text = ""
    for part in _parts(text_in, _part_chars(context_tokens, max_tokens)):
        if text:
            part = f"Earlier summary:\n{text}\n\n{part}"
        text = await _ask(model, prompt, part, slot=slot, max_tokens=max_tokens)
        if not text:
            return None
    last = older[-1].id
    store.save_summary(
        conversation_id, conv.active_leaf_id or last, last, text, first_message_id=first
    )
    return last, text


async def _ask(
    model: ChatModel, prompt: str, text: str, *, slot: Callable[[], Any], max_tokens: int
) -> str:
    messages = [ChatMessage("system", prompt), ChatMessage("user", text)]
    parts: list[str] = []
    with anyio.fail_after(TIMEOUT_SECONDS):
        async with slot():
            async for chunk in model.stream(messages, [], max_tokens=max_tokens, temperature=0.2):
                if isinstance(chunk, str):
                    parts.append(chunk)
                elif isinstance(chunk, ModelTurn) and not parts:
                    parts.append(chunk.text)
    return "".join(parts).strip()

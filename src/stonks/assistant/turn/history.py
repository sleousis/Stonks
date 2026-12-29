"""The stored branch as model messages."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from stonks.assistant.chat_store import MessageRow
from stonks.assistant.context import ContextOverflow, estimate_tokens, fit_history
from stonks.assistant.model import ChatMessage
from stonks.assistant.prompt import chat_system_prompt
from stonks.assistant.turn.types import ImagesFor
from stonks.assistant.turn.words import BTW_NOTE, CANCELLED


def _untrusted(content: str, name: str | None) -> str:
    body = re.sub(r"<(/?)tool_result", r"&lt;\1tool_result", content or "")
    return f'<tool_result name="{name}" trust="untrusted">\n{body}\n</tool_result>'


def history_messages(
    path: list[MessageRow], *, vision: bool, images_for: ImagesFor | None, current_user: int | None
) -> list[ChatMessage]:
    """The active path as model messages: tool results marked untrusted,
    reasoning left out (CHAT-STREAM-7), every tool call answered
    (CHAT-FAIL-6), orphan tool rows dropped."""
    out: list[ChatMessage] = []
    answered: set[str] = {m.tool_call_id for m in path if m.role == "tool" and m.tool_call_id}
    known: set[str] = set()
    for m in path:
        if m.role == "system":
            out.append(ChatMessage("system", m.content))
            continue
        if m.role == "tool":
            if m.tool_call_id not in known:
                continue
            out.append(
                ChatMessage(
                    "tool",
                    _untrusted(m.content, m.tool_name),
                    tool_call_id=m.tool_call_id,
                    name=m.tool_name,
                )
            )
            continue
        if m.role == "assistant":
            calls = m.tool_calls
            known.update(c.id for c in calls)
            if not m.content and not calls:
                continue
            out.append(ChatMessage("assistant", m.content, tool_calls=calls))
            for c in calls:
                if c.id not in answered:
                    out.append(
                        ChatMessage("tool", json.dumps(CANCELLED), tool_call_id=c.id, name=c.name)
                    )
            continue
        text = m.content
        note = refs_note(m.context_refs)
        if note:
            text = f"{note}\n\n{text}" if text else note
        images: tuple[bytes, ...] = ()
        if images_for is not None and m.attachments:
            parts, imgs = images_for(m)
            if parts:
                text = "\n\n".join([*parts, text]) if text else "\n\n".join(parts)
            if vision and m.id == current_user:
                images = imgs
        out.append(ChatMessage("user", text, images=images))
    # tool rows whose answers came out of order: keep them right after
    return out


def refs_note(refs: Sequence[dict[str, Any]]) -> str:
    """The @ chips of a user message for the model (CHAT-CONV-11): kind, id
    and the server's label of each one the person may see. A gone chip, or
    one stored before the server resolved chips (no label), is left out, so
    the model never names what the owner check refused."""
    shown = [
        f"{r.get('kind')} {r.get('id')} ({r.get('label')})"
        for r in refs
        if r.get("id") and r.get("label") and not r.get("gone")
    ]
    return f"References in this message: {'; '.join(shown)}." if shown else ""


def by_turn(messages: list[ChatMessage]) -> list[list[ChatMessage]]:
    """Messages grouped into turns (each starts at a user message)."""
    turns: list[list[ChatMessage]] = []
    for m in messages:
        if m.role == "user" or not turns:
            turns.append([m])
        else:
            turns[-1].append(m)
    return turns


def btw_messages(
    path: list[MessageRow], question: str, *, context_tokens: int, reserve_tokens: int = 1024
) -> list[ChatMessage]:
    """The model messages for a side question (/btw): the chat so far, no
    tools, then the question. Nothing of it is stored."""
    system = chat_system_prompt() + BTW_NOTE
    history = [
        m
        for m in history_messages(path, vision=False, images_for=None, current_user=None)
        if m.role != "tool" and not m.tool_calls
    ]
    turns = by_turn(history)
    try:
        kept, _dropped = fit_history(
            estimate_tokens(system) + estimate_tokens(question),
            turns,
            context_tokens=context_tokens,
            reserve_tokens=reserve_tokens,
        )
    except ContextOverflow:
        kept = []  # the last turn alone is too long: the question goes without it
    return [ChatMessage("system", system), *kept, ChatMessage("user", question)]

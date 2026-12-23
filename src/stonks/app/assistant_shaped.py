"""What shaped an answer, for its info popover (CHAT-SAFE-30, HAX G11).

The answer's ``meta.info`` already names the model and its speed. This adds
the rest of what went into the turn: the chat's skill and its version, the
version of the person's custom instructions, the files attached to the
person's message, the saved memories the turn read (CHAT-MEM-12: none
when the chat has memory off or is temporary) and the tools that answered.
Claims an answer makes about earlier messages are listed from its
grounding (``memoryClaims``).

Each part is read alone and a failure leaves it out: the popover never
blocks the answer.
"""

from __future__ import annotations

from typing import Any

from stonks.logging import get_logger

_log = get_logger("stonks.app.assistant_shaped")


def shaped_by(chat: Any, plan: Any, state: Any) -> dict[str, Any]:
    """``skill``, ``skillVersion``, ``instructionsVersion``, ``attachments``,
    ``memories`` and ``tools`` for the answer of ``plan``'s turn (camelCase, as the
    console reads them). Parts that do not apply are left out."""
    out: dict[str, Any] = {}
    try:
        conv = chat.store.conversation(plan.conversation_id)
        skill_id = conv.skill_id if conv is not None else None
        skill = chat.skill_store.get(plan.owner_id, skill_id) if skill_id else None
        if skill is not None:
            out["skill"] = skill.name
            out["skillVersion"] = int(skill.version)
    except Exception as exc:
        _log.warning("assistant.shaped_skill_failed", error=type(exc).__name__)
    try:
        conv = chat.store.conversation(plan.conversation_id)
        if conv is not None and not (conv.memory_off or conv.temporary):
            used = [m.text for m in chat.store.memories(plan.owner_id)]
            if used:
                out["memories"] = used
    except Exception as exc:
        _log.warning("assistant.shaped_memories_failed", error=type(exc).__name__)
    try:
        prefs = chat.store.prefs(plan.owner_id)
        version = int(prefs.get("instructions_version") or 0)
        if version and str(prefs.get("instructions") or "").strip():
            out["instructionsVersion"] = version
    except Exception as exc:
        _log.warning("assistant.shaped_instructions_failed", error=type(exc).__name__)
    try:
        message = chat.store.message(plan.user_message_id) if plan.user_message_id else None
        ids = list(message.attachments) if message is not None else []
        if ids:
            out["attachments"] = [a.name for a in chat.attachments.many(plan.owner_id, ids)]
    except Exception as exc:
        _log.warning("assistant.shaped_attachments_failed", error=type(exc).__name__)
    tools: list[str] = []
    for payload in getattr(state, "tool_payloads", ()):
        name = str(payload.get("tool") or "")
        if name and name not in tools:
            tools.append(name)
    if tools:
        out["tools"] = tools
    return out

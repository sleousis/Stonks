"""Rows of the chat store as API views (design section 5.3)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from stonks.app.assistant_views import (
    ContextRefView,
    ConversationView,
    InterruptView,
    MessageView,
    QueueItemView,
    QueueSnapshotView,
    ToolCallView,
    VersionInfoView,
)
from stonks.assistant import catalog
from stonks.assistant.chat_store import (
    ConversationRow,
    InterruptRow,
    MessageRow,
    epoch_ms,
)


def _dt(iso: str | None) -> datetime | None:
    return datetime.fromisoformat(iso) if iso else None


def conversation_view(
    c: ConversationRow,
    *,
    running: bool = False,
    waiting_card: bool = False,
    pending_orders: int = 0,
) -> ConversationView:
    created = _dt(c.created_at)
    updated = _dt(c.updated_at)
    assert created is not None and updated is not None
    return ConversationView(
        id=c.id,
        title=c.title or "New chat",
        title_source=c.title_source,  # type: ignore[arg-type]
        pinned=c.pinned_at is not None,
        archived=c.archived_at is not None,
        deleted=c.deleted_at is not None,
        purge_after=_dt(c.purge_after),
        research_only=c.research_only,
        thinking=c.thinking,
        ask_before_change=c.mode == "ask",
        mode=c.mode,  # type: ignore[arg-type]
        tool_categories=list(c.tool_categories),
        model=c.model,
        running=running,
        unread=c.last_seq > c.seen_seq,
        pending_orders=pending_orders,
        waiting_card=waiting_card,
        last_seq=c.last_seq,
        source_conversation_id=c.source_conversation_id,
        memory_off=c.memory_off,
        context_pct=c.context_pct,
        temporary=c.temporary,
        source_message_id=c.source_message_id,
        created_at=created,
        updated_at=updated,
    )


def ref_views(refs: list[dict[str, Any]]) -> list[ContextRefView]:
    return [
        ContextRefView(
            kind=str(r.get("kind", "")),
            id=str(r.get("id", "")),
            label=str(r.get("label") or r.get("id", "")),
            gone=bool(r.get("gone", False)),
        )
        for r in refs
    ]


def live_cards(meta: dict[str, Any], *, running: bool) -> dict[str, Any]:
    """``meta`` with each suggested-order card's trading-run line set from
    now (CHAT-MKT-10): a pending card waits only while a run writes, so the
    line goes once the run ends. The stored meta is left as it is."""
    cards = meta.get("suggestedOrders")
    if not isinstance(cards, list):
        return meta
    fresh: list[Any] = []
    for c in cards:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(c, dict):
            card: dict[str, Any] = {str(k): v for k, v in c.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            card["waitingForTradingRun"] = running and card.get("status") == "pending"
            fresh.append(card)
        else:
            fresh.append(c)
    return {**meta, "suggestedOrders": fresh}


def message_view(m: MessageRow) -> MessageView:
    created = _dt(m.created_at)
    assert created is not None
    return MessageView(
        id=m.id,
        parent_id=m.parent_id,
        role=m.role,  # type: ignore[arg-type]
        content=m.content,
        status=m.status,
        reasoning=m.reasoning,
        reasoning_ms=m.reasoning_ms,
        tool_calls=[
            ToolCallView(id=c.id, name=c.name, arguments=dict(c.arguments))
            for c in m.tool_calls
            if c.name not in catalog.HIDDEN_TOOLS  # the plan shows as its own card
        ],
        tool_call_id=m.tool_call_id,
        tool_name=m.tool_name,
        context_refs=ref_views(m.context_refs),
        meta=m.meta,
        feedback=m.feedback,  # type: ignore[arg-type]
        turn_id=m.turn_id,
        client_message_id=m.client_message_id,
        created_at=created,
    )


def interrupt_view(i: InterruptRow, now_ms: int) -> InterruptView:
    expires = epoch_ms(i.expires_at) or 0
    return InterruptView(
        id=i.id,
        reason="question" if i.kind == "question" else "confirm",
        tool_call_id=i.tool_call_id,
        expires_at=expires,
        expired=expires <= now_ms,
        turn_id=i.turn_id,
        payload=i.payload,
    )


def queue_view(snapshot: dict[str, Any]) -> QueueSnapshotView:
    return QueueSnapshotView.model_validate(snapshot)


def queue_item_view(item: dict[str, Any]) -> QueueItemView:
    return QueueItemView.model_validate(item)


def versions(
    messages: list[MessageRow], path_ids: set[int], wrote: dict[int, bool]
) -> list[VersionInfoView]:
    """Branch points on the active path: siblings of the same role under one parent."""
    children: dict[int | None, list[MessageRow]] = {}
    for m in messages:
        if m.role in ("user", "assistant") and not (m.role == "assistant" and m.parent_id is None):
            children.setdefault(m.parent_id, []).append(m)
    out: list[VersionInfoView] = []
    for kids in children.values():
        by_role: dict[str, list[MessageRow]] = {}
        for k in kids:
            by_role.setdefault(k.role, []).append(k)
        for siblings in by_role.values():
            if len(siblings) < 2:
                continue
            shown = next((s for s in siblings if s.id in path_ids), None)
            if shown is None:
                continue
            ids = sorted(s.id for s in siblings)
            out.append(
                VersionInfoView(
                    message_id=shown.id,
                    index=ids.index(shown.id) + 1,
                    count=len(ids),
                    sibling_ids=ids,
                    changed_data=[wrote.get(i, False) for i in ids],
                )
            )
    return sorted(out, key=lambda v: v.message_id)

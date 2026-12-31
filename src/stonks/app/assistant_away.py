"""What happened in or for a chat while you were away (CHAT-FAIL-25).

A chat remembers when you last saw it (``assistant_conversations.seen_at``,
set while it is open and visible). When you come back (a reload, a tab made
visible, a reopen) the chat shows one line at the point of return for each
thing that happened since then:

- an answer finished or failed (``assistant_turns``),
- a suggested order of this chat expired, or was approved or rejected
  elsewhere (``order_drafts``),
- a lab run this chat started finished or failed (``lab_runs`` by the job id
  the chat's ``run_lab`` call returned),
- a trading halt opened that covers you (``risk_halts``: global, yours, or
  one of your portfolios).

Read only. Each source fails alone: a missing table or a bad row never
stops the chat from opening.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any

from stonks.app.assistant_views import AwayItemView, WhileAwayView
from stonks.assistant.chat_store import MessageRow
from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.assistant_away")

#: At most this many lines: a long absence shows the newest.
MAX_ITEMS = 20

StateFactory = Callable[[], AbstractContextManager[SqliteState]]


def parse_time(value: Any) -> datetime | None:
    """An ISO time from a state column, in UTC; None when empty or bad."""
    if not value:
        return None
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def while_away(
    state: StateFactory,
    *,
    conversation_id: str,
    owner_id: str,
    seen_seq: int,
    seen_at: str | None,
    path: list[MessageRow],
    all_messages: Iterable[MessageRow],
    now: datetime | None = None,
) -> WhileAwayView | None:
    """The lines since ``seen_at``; None when the chat was never seen (so a
    chat from before this change shows nothing) or nothing happened."""
    since = parse_time(seen_at)
    if since is None:
        return None
    moment = now or SYSTEM_CLOCK.now()
    items: list[AwayItemView] = []
    for source in (
        lambda s: _turns(s, conversation_id, since),
        lambda s: _drafts(s, conversation_id, since, moment),
        lambda s: _lab_runs(s, _job_ids(all_messages), since),
        lambda s: _halts(s, owner_id, since),
    ):
        try:
            with state() as s:
                items.extend(source(s))
        except Exception as exc:  # one source failing never stops the chat opening
            _log.warning("assistant_away.source_failed", error=type(exc).__name__)
    if not items:
        return None
    items.sort(key=lambda i: i.at)
    after = None
    for m in path:
        created = parse_time(m.created_at)
        if created is not None and created <= since:
            after = m.id
    return WhileAwayView(
        since_seq=seen_seq, seen_at=since, after_message_id=after, items=items[-MAX_ITEMS:]
    )


def _turns(s: SqliteState, conversation_id: str, since: datetime) -> list[AwayItemView]:
    out: list[AwayItemView] = []
    rows = s.sql(
        "SELECT id, status, outcome, finished_at FROM assistant_turns"
        " WHERE conversation_id = ? AND finished_at IS NOT NULL",
        [conversation_id],
    )
    for r in rows:
        at = parse_time(r["finished_at"])
        if at is None or at <= since:
            continue
        status = str(r["status"])
        if status in ("failed", "interrupted"):
            out.append(AwayItemView(kind="answer_failed", at=at, ref=str(r["id"])))
        elif status == "done":
            out.append(AwayItemView(kind="answer_finished", at=at, ref=str(r["id"])))
    return out


def _drafts(
    s: SqliteState, conversation_id: str, since: datetime, now: datetime
) -> list[AwayItemView]:
    out: list[AwayItemView] = []
    rows = s.sql(
        "SELECT id, ticker, status, expires_at, decided_at FROM order_drafts"
        " WHERE conversation_id = ?",
        [conversation_id],
    )
    for r in rows:
        status = str(r["status"])
        label = str(r["ticker"])
        ref = str(r["id"])
        if status in ("placed", "rejected"):
            at = parse_time(r["decided_at"])
            if at is not None and at > since:
                kind = "draft_approved" if status == "placed" else "draft_rejected"
                out.append(AwayItemView(kind=kind, at=at, label=label, ref=ref))
        elif status in ("expired", "pending"):
            at = parse_time(r["expires_at"])
            if at is not None and since < at <= now:
                out.append(AwayItemView(kind="draft_expired", at=at, label=label, ref=ref))
    return out


def _job_ids(messages: Iterable[MessageRow]) -> list[str]:
    """Job ids from this chat's tool results (``run_lab`` returns its job)."""
    found: list[str] = []
    for m in messages:
        if m.role != "tool" or "job_" not in (m.content or ""):
            continue
        try:
            payload = json.loads(m.content)
        except ValueError:
            continue
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            continue
        for key in ("id", "job_id", "jobId"):
            value = result.get(key)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            if isinstance(value, str) and value.startswith("job_"):
                found.append(value)
    return found


def _lab_runs(s: SqliteState, job_ids: list[str], since: datetime) -> list[AwayItemView]:
    if not job_ids:
        return []
    marks = ", ".join("?" for _ in job_ids)
    rows = s.sql(
        "SELECT id, strategy_class, finished_at, verdict, error FROM lab_runs"
        f" WHERE job_id IN ({marks}) AND finished_at IS NOT NULL",
        job_ids,
    )
    out: list[AwayItemView] = []
    for r in rows:
        at = parse_time(r["finished_at"])
        if at is None or at <= since:
            continue
        failed = r["verdict"] == "error" or bool(r["error"])
        label = str(r["strategy_class"]).rsplit(":", 1)[-1]
        out.append(
            AwayItemView(
                kind="lab_failed" if failed else "lab_finished",
                at=at,
                label=label,
                ref=str(r["id"]),
            )
        )
    return out


def _halts(s: SqliteState, owner_id: str, since: datetime) -> list[AwayItemView]:
    rows = s.sql(
        "SELECT h.id, h.scope, h.tripped_at, p.name AS portfolio FROM risk_halts h"
        " LEFT JOIN portfolios p ON p.id = h.portfolio_id"
        " WHERE h.scope = 'global' OR (h.scope = 'user' AND h.user_id = ?)"
        " OR (h.scope = 'portfolio' AND p.owner_id = ?)",
        [owner_id, owner_id],
    )
    out: list[AwayItemView] = []
    for r in rows:
        at = parse_time(r["tripped_at"])
        if at is None or at <= since:
            continue
        label = str(r["portfolio"]) if r["scope"] == "portfolio" and r["portfolio"] else None
        out.append(
            AwayItemView(
                kind="halt_opened", at=at, label=label or str(r["scope"]), ref=str(r["id"])
            )
        )
    return out

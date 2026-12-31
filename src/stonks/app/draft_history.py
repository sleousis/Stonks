"""The revision history of a Studio draft (REQ-STRAT-STUDIO-18).

Every create, edit, rename, restore and duplicate keeps the draft's content
as one ``draft_revisions`` row. Both ways of changing a draft write here: a
saved form (``StudioService``) and an edit of its blocks (``StudioFlow``).
Edits by the same person within :data:`REVISION_JOIN` join the newest edit
row, so saving as you type does not fill the table.

A revision that was tested or put on trial is a fact somebody saw a result
of (REQ-FLOW-VER-1): a later edit never joins it, and it is never thinned
out. The others are, after :data:`THIN_AFTER`, to the last one of each week.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK

RevisionChange = Literal["created", "edited", "renamed", "restored", "duplicated"]

#: Edits by one person within this time join one revision.
REVISION_JOIN = timedelta(minutes=10)

#: How long every revision is kept. An older one that was never tested and
#: never on trial goes when a later one of the same week is kept.
THIN_AFTER = timedelta(days=90)

#: What a revision keeps of the draft, and what a restore puts back. The
#: blocks document and its layout are kept too, so a draft made of blocks
#: comes back as blocks.
CONTENT = ("name", "spec_json", "source_code", "flow_json", "view_json")


def _now() -> str:
    return SYSTEM_CLOCK.now().isoformat()


def actor_of(actor: str | None, owner_id: str | None) -> str:
    """Who a revision or an audit row names: the caller, else the draft's
    owner, else the Studio itself (the shell on an install with no people)."""
    if actor and actor.strip():
        return actor
    return f"user:{owner_id}" if owner_id else "studio"


def record_revision(
    state: Any,
    draft_id: str,
    change: RevisionChange,
    *,
    actor: str,
    restored_from: int | None = None,
) -> None:
    """Keep the draft's content as it is now as a revision. An edit or a
    rename that changes nothing is not kept. One that follows an edit or a
    rename by the same person less than :data:`REVISION_JOIN` ago joins it."""
    row = state.sql(f"SELECT {', '.join(CONTENT)} FROM strategy_drafts WHERE id = ?", [draft_id])[0]
    content = [row[column] for column in CONTENT]
    last = state.sql(
        "SELECT * FROM draft_revisions WHERE draft_id = ? ORDER BY number DESC LIMIT 1",
        [draft_id],
    )
    now = _now()
    if last and change in ("edited", "renamed"):
        newest = last[0]
        if [newest[column] for column in CONTENT] == content:
            return
        recent = datetime.fromisoformat(now) - datetime.fromisoformat(newest["updated_at"])
        if (
            newest["change"] in ("edited", "renamed")
            and newest["tested_at"] is None
            and newest["trial_at"] is None
            and newest["actor"] == actor
            and recent < REVISION_JOIN
        ):
            joined = "edited" if "edited" in (change, newest["change"]) else "renamed"
            sets = ", ".join(f"{column} = ?" for column in CONTENT)
            state.execute(
                f"UPDATE draft_revisions SET {sets}, change = ?, updated_at = ? WHERE id = ?",
                [*content, joined, now, newest["id"]],
            )
            return
    number = (last[0]["number"] if last else 0) + 1
    columns = ", ".join(CONTENT)
    state.execute(
        f"INSERT INTO draft_revisions (draft_id, number, change, {columns},"
        " restored_from, actor, created_at, updated_at)"
        f" VALUES (?, ?, ?, {', '.join('?' * len(CONTENT))}, ?, ?, ?, ?)",
        [draft_id, number, change, *content, restored_from, actor, now, now],
    )
    _thin_out(state, draft_id, datetime.fromisoformat(now) - THIN_AFTER)


def _thin_out(state: Any, draft_id: str, before: datetime) -> None:
    """Drop the old revisions nobody tested, but the first one and the last
    of each week."""
    rows = state.sql(
        "SELECT id, number, updated_at, tested_at, trial_at FROM draft_revisions"
        " WHERE draft_id = ? ORDER BY number DESC",
        [draft_id],
    )
    weeks: set[tuple[int, int]] = set()
    gone: list[int] = []
    for row in rows:
        at = datetime.fromisoformat(row["updated_at"])
        if at >= before:
            continue
        week = at.isocalendar()[:2]
        kept = row["number"] == 1 or row["tested_at"] or row["trial_at"]
        if not kept and week in weeks:
            gone.append(row["id"])
        weeks.add(week)
    for revision_id in gone:
        state.execute("DELETE FROM draft_revisions WHERE id = ?", [revision_id])


def keep_revision(state: Any, draft_id: str, why: Literal["tested", "trial"]) -> int | None:
    """Mark the revision the draft holds now as tested or put on trial, and
    give its number."""
    rows = state.sql(
        "SELECT id, number FROM draft_revisions WHERE draft_id = ? ORDER BY number DESC LIMIT 1",
        [draft_id],
    )
    if not rows:
        return None
    column = "tested_at" if why == "tested" else "trial_at"
    state.execute(
        f"UPDATE draft_revisions SET {column} = COALESCE({column}, ?) WHERE id = ?",
        [_now(), rows[0]["id"]],
    )
    return int(rows[0]["number"])


def put_back(state: Any, draft_id: str, revision: Any) -> None:
    """Write a stored revision's content into the draft. The draft's own
    revision counter moves on, so a page opened before the restore cannot
    overwrite it (REQ-FLOW-VER-2)."""
    sets = ", ".join(f"{column} = ?" for column in CONTENT)
    state.execute(
        f"UPDATE strategy_drafts SET {sets}, updated_at = ?, revision = revision + 1 WHERE id = ?",
        [*(revision[column] for column in CONTENT), _now(), draft_id],
    )

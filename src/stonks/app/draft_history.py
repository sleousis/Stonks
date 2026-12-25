"""The revision history of a Studio draft (REQ-STRAT-STUDIO-18).

Every create, edit, rename, restore and duplicate keeps the draft's content
as one ``draft_revisions`` row. Both ways of changing a draft write here: a
saved form (``StudioService``) and an edit of its blocks (``StudioFlow``).
Edits by the same person within :data:`REVISION_JOIN` join the newest edit
row, so saving as you type does not fill the table.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK

RevisionChange = Literal["created", "edited", "renamed", "restored", "duplicated"]

#: Edits by one person within this time join one revision.
REVISION_JOIN = timedelta(minutes=10)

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


def put_back(state: Any, draft_id: str, revision: Any) -> None:
    """Write a stored revision's content into the draft. The draft's own
    revision counter moves on, so a page opened before the restore cannot
    overwrite it (REQ-FLOW-VER-2)."""
    sets = ", ".join(f"{column} = ?" for column in CONTENT)
    state.execute(
        f"UPDATE strategy_drafts SET {sets}, updated_at = ?, revision = revision + 1 WHERE id = ?",
        [*(revision[column] for column in CONTENT), _now(), draft_id],
    )

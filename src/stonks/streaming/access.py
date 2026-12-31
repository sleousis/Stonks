"""Whose live prices these are (owner decision LEAD7, REQ-LEAD-LIVE-9).

The vendor's live prices come through the install's data key. They are for
the holder of that key: the person who runs the install, which is its first
active admin. Everyone else may see them only after an admin recorded that
the vendor agreed in writing (:func:`record_answer`). No answer, or a
refusal, changes nothing.

The agreement is the vendor's own, so it covers that vendor's stream only.
Prices from a broker login (source ``ibkr``) are never shared by it: they
belong to the person who signed in (``app/personal_prices.py``,
REQ-LEAD-LIVE-8).

Everything that uses a live price for a person asks :func:`may_use_live`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from stonks.store.state import SqliteState

Answer = Literal["agreed", "refused"]
#: The vendors whose written answer can open their live prices to others.
VENDORS: tuple[str, ...] = ("eodhd",)
DEFAULT_SOURCE = "eodhd"


@dataclass(frozen=True)
class VendorAnswer:
    source: str
    answer: Answer
    #: The date on the vendor's answer.
    answered_on: date
    #: Where the answer is kept.
    note: str
    recorded_by: str
    recorded_at: datetime


def key_holder(state: SqliteState) -> str | None:
    """The id of the person who holds the install's data key, ``None``
    before the first admin exists."""
    rows = state.sql(
        "SELECT id FROM users WHERE kind = 'human' AND status = 'active' AND role = 'admin'"
        " ORDER BY created_at, id LIMIT 1"
    )
    return str(rows[0]["id"]) if rows else None


def latest_answer(state: SqliteState, source: str = DEFAULT_SOURCE) -> VendorAnswer | None:
    """What ``source``'s vendor answered last, ``None`` before any answer."""
    rows = state.sql(
        "SELECT * FROM live_price_agreements WHERE source = ? ORDER BY id DESC LIMIT 1", [source]
    )
    if not rows:
        return None
    r = rows[0]
    return VendorAnswer(
        source=str(r["source"]),
        answer="agreed" if r["answer"] == "agreed" else "refused",
        answered_on=date.fromisoformat(r["answered_on"]),
        note=str(r["note"]),
        recorded_by=str(r["recorded_by"]),
        recorded_at=datetime.fromisoformat(r["recorded_at"]),
    )


def record_answer(
    state: SqliteState,
    *,
    source: str,
    answer: Answer,
    answered_on: date,
    note: str,
    actor: str,
    now: datetime,
) -> VendorAnswer:
    """Add the vendor's written answer. The caller checks who may do this."""
    if source not in VENDORS:
        raise ValueError(f"no written answer can be recorded for {source!r}")
    if answered_on > now.astimezone(UTC).date():
        raise ValueError("the date of the answer cannot be in the future")
    if not note.strip():
        raise ValueError("say where the written answer is kept")
    state.execute(
        "INSERT INTO live_price_agreements"
        " (source, answer, answered_on, note, recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?)",
        [
            source,
            answer,
            answered_on.isoformat(),
            note.strip(),
            actor,
            now.astimezone(UTC).isoformat(timespec="seconds"),
        ],
    )
    kept = latest_answer(state, source)
    assert kept is not None
    return kept


def shared_with_everyone(state: SqliteState, source: str = DEFAULT_SOURCE) -> bool:
    """Whether the vendor agreed that others than the key holder see its
    live prices."""
    if source not in VENDORS:
        return False
    answer = latest_answer(state, source)
    return answer is not None and answer.answer == "agreed"


def may_use_live(state: SqliteState, user_id: str | None, source: str = DEFAULT_SOURCE) -> bool:
    """Whether the install's live prices may be shown to, or used for, this
    person."""
    if user_id is None:
        return False
    if user_id == key_holder(state):
        return True
    return shared_with_everyone(state, source) and bool(
        state.sql(
            "SELECT 1 FROM users WHERE id = ? AND kind = 'human' AND status = 'active'", [user_id]
        )
    )


def people_with_live(state: SqliteState, source: str = DEFAULT_SOURCE) -> list[str]:
    """Everyone the install's live prices are for, the key holder first."""
    holder = key_holder(state)
    if holder is None or not shared_with_everyone(state, source):
        return [holder] if holder is not None else []
    rows = state.sql(
        "SELECT id FROM users WHERE kind = 'human' AND status = 'active' ORDER BY created_at, id"
    )
    return [holder, *(str(r["id"]) for r in rows if r["id"] != holder)]

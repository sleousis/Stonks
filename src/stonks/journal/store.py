"""The journal's own rows (SQLite 050): a person's playbooks, and per trade
the playbook, whether the plan was followed, a review, tags and mistakes.
Each save of a review also adds a version (SQLite 092), so earlier
versions stay readable with who saved them and when (REQ-BOOKS-JRN-22).

No ownership checks here: the service resolves the portfolio and the
playbook owner first (:mod:`stonks.app.journal`).
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from stonks.store.state import SqliteState

LabelKind = Literal["tag", "mistake"]
MAX_LABEL = 40
MAX_LABELS = 20
#: Most playbooks one person keeps, archived ones included (REQ-BOOKS-LIM-1).
MAX_PLAYBOOKS = 200
#: Most distinct tags, and most distinct mistakes, used in one portfolio.
MAX_DISTINCT_LABELS = 500


class JournalStoreError(ValueError):
    """A write the journal refuses (a bad label, a duplicate name)."""


class JournalLimitError(JournalStoreError):
    """A write past a per-person or per-portfolio total (REQ-BOOKS-LIM-1)."""


@dataclass(frozen=True)
class Playbook:
    id: str
    owner_id: str
    name: str
    description: str | None
    archived: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Annotation:
    trade_id: int
    playbook_id: str | None
    followed_plan: bool | None
    review: str | None
    tags: tuple[str, ...]
    mistakes: tuple[str, ...]
    updated_by: str
    updated_at: str
    #: The trade as it was at the last save, kept for an orphaned review
    #: (REQ-BOOKS-JRN-24): ticker, entry time and last exit time (ISO).
    ticker: str | None = None
    entry_at: str | None = None
    exit_at: str | None = None


@dataclass(frozen=True)
class TradeSnapshot:
    """What a review remembers of its trade."""

    ticker: str
    entry_at: str
    exit_at: str | None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def normalize_labels(labels: Iterable[str]) -> tuple[str, ...]:
    """Trimmed, lower case, inner spaces collapsed, duplicates dropped, in
    the order given."""
    out: dict[str, None] = {}
    for raw in labels:
        label = re.sub(r"\s+", " ", raw).strip().lower()
        if not label:
            continue
        if len(label) > MAX_LABEL:
            raise JournalStoreError(f"a label has at most {MAX_LABEL} characters: {label!r}")
        out[label] = None
    if len(out) > MAX_LABELS:
        raise JournalStoreError(f"at most {MAX_LABELS} labels of each kind")
    return tuple(out)


# ---- annotations -------------------------------------------------------------------


def load_annotations(state: SqliteState, portfolio_id: str) -> dict[int, Annotation]:
    rows = state.sql(
        "SELECT trade_id, playbook_id, followed_plan, review, updated_by, updated_at,"
        " ticker, entry_at, exit_at FROM trade_annotations WHERE portfolio_id = ?",
        [portfolio_id],
    )
    labels: dict[tuple[int, str], list[str]] = {}
    for r in state.sql(
        "SELECT trade_id, kind, label FROM trade_labels WHERE portfolio_id = ?"
        " ORDER BY trade_id, kind, label",
        [portfolio_id],
    ):
        labels.setdefault((int(r["trade_id"]), r["kind"]), []).append(r["label"])
    return {
        int(r["trade_id"]): Annotation(
            trade_id=int(r["trade_id"]),
            playbook_id=r["playbook_id"],
            followed_plan=None if r["followed_plan"] is None else bool(r["followed_plan"]),
            review=r["review"],
            tags=tuple(labels.get((int(r["trade_id"]), "tag"), ())),
            mistakes=tuple(labels.get((int(r["trade_id"]), "mistake"), ())),
            updated_by=r["updated_by"],
            updated_at=r["updated_at"],
            ticker=r["ticker"],
            entry_at=r["entry_at"],
            exit_at=r["exit_at"],
        )
        for r in rows
    }


def save_annotation(
    state: SqliteState,
    portfolio_id: str,
    trade_id: int,
    *,
    playbook_id: str | None,
    followed_plan: bool | None,
    review: str | None,
    tags: Iterable[str],
    mistakes: Iterable[str],
    actor: str,
    snapshot: TradeSnapshot | None = None,
) -> Annotation:
    """Replace a trade's annotation and labels in one transaction, and
    remember the trade as ``snapshot`` says it is now."""
    tag_list, mistake_list = normalize_labels(tags), normalize_labels(mistakes)
    text = review.strip() if review is not None and review.strip() else None
    now = _now()
    plan = None if followed_plan is None else int(followed_plan)
    with state.transaction():
        _check_distinct(state, portfolio_id, trade_id, "tag", tag_list)
        _check_distinct(state, portfolio_id, trade_id, "mistake", mistake_list)
        state.execute(
            "INSERT INTO trade_annotations (portfolio_id, trade_id, playbook_id, followed_plan,"
            " review, updated_by, updated_at, ticker, entry_at, exit_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (portfolio_id, trade_id) DO UPDATE SET"
            " playbook_id = excluded.playbook_id, followed_plan = excluded.followed_plan,"
            " review = excluded.review, updated_by = excluded.updated_by,"
            " updated_at = excluded.updated_at,"
            " ticker = COALESCE(excluded.ticker, trade_annotations.ticker),"
            " entry_at = COALESCE(excluded.entry_at, trade_annotations.entry_at),"
            " exit_at = CASE WHEN excluded.ticker IS NULL THEN trade_annotations.exit_at"
            " ELSE excluded.exit_at END",
            [
                portfolio_id,
                trade_id,
                playbook_id,
                plan,
                text,
                actor,
                now,
                snapshot.ticker if snapshot else None,
                snapshot.entry_at if snapshot else None,
                snapshot.exit_at if snapshot else None,
            ],
        )
        state.execute(
            "DELETE FROM trade_labels WHERE portfolio_id = ? AND trade_id = ?",
            [portfolio_id, trade_id],
        )
        for kind, labels in (("tag", tag_list), ("mistake", mistake_list)):
            for label in labels:
                state.execute(
                    "INSERT INTO trade_labels (portfolio_id, trade_id, kind, label)"
                    " VALUES (?, ?, ?, ?)",
                    [portfolio_id, trade_id, kind, label],
                )
        state.execute(
            "INSERT INTO trade_review_versions (portfolio_id, trade_id, version, playbook_id,"
            " followed_plan, review, tags_json, mistakes_json, saved_by, saved_at)"
            " SELECT ?, ?, COALESCE(MAX(version), 0) + 1, ?, ?, ?, ?, ?, ?, ?"
            " FROM trade_review_versions WHERE portfolio_id = ? AND trade_id = ?",
            [
                portfolio_id,
                trade_id,
                playbook_id,
                plan,
                text,
                json.dumps(sorted(tag_list)),
                json.dumps(sorted(mistake_list)),
                actor,
                now,
                portfolio_id,
                trade_id,
            ],
        )
    return Annotation(
        trade_id=trade_id,
        playbook_id=playbook_id,
        followed_plan=followed_plan,
        review=text,
        tags=tuple(sorted(tag_list)),
        mistakes=tuple(sorted(mistake_list)),
        updated_by=actor,
        updated_at=now,
        ticker=snapshot.ticker if snapshot else None,
        entry_at=snapshot.entry_at if snapshot else None,
        exit_at=snapshot.exit_at if snapshot else None,
    )


def _check_distinct(
    state: SqliteState,
    portfolio_id: str,
    trade_id: int,
    kind: LabelKind,
    labels: tuple[str, ...],
) -> None:
    """Refuse a save that would take the portfolio past
    :data:`MAX_DISTINCT_LABELS` distinct labels of ``kind``."""
    if not labels:
        return
    rows = state.sql(
        "SELECT DISTINCT label FROM trade_labels WHERE portfolio_id = ? AND kind = ?"
        " AND trade_id != ?",
        [portfolio_id, kind, trade_id],
    )
    used = {r["label"] for r in rows}
    if len(used | set(labels)) > MAX_DISTINCT_LABELS and set(labels) - used:
        raise JournalLimitError(
            f"a portfolio has at most {MAX_DISTINCT_LABELS} distinct {kind}s:"
            f" reuse one of yours or remove one first"
        )


def used_labels(state: SqliteState, portfolio_id: str) -> dict[LabelKind, list[str]]:
    """Every tag and mistake used in one portfolio, for suggestions."""
    out: dict[LabelKind, list[str]] = {"tag": [], "mistake": []}
    for r in state.sql(
        "SELECT DISTINCT kind, label FROM trade_labels WHERE portfolio_id = ? ORDER BY label",
        [portfolio_id],
    ):
        out[r["kind"]].append(r["label"])
    return out


@dataclass(frozen=True)
class ReviewVersion:
    """One save of a trade's review, as it was (REQ-BOOKS-JRN-22)."""

    version: int
    playbook_id: str | None
    followed_plan: bool | None
    review: str | None
    tags: tuple[str, ...]
    mistakes: tuple[str, ...]
    saved_by: str
    saved_at: str


def _labels_of(raw: str | None) -> tuple[str, ...]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return ()
    return tuple(str(v) for v in value) if isinstance(value, list) else ()


def review_history(state: SqliteState, portfolio_id: str, trade_id: int) -> list[ReviewVersion]:
    """Every saved version of a trade's review, newest first."""
    rows = state.sql(
        "SELECT version, playbook_id, followed_plan, review, tags_json, mistakes_json,"
        " saved_by, saved_at FROM trade_review_versions"
        " WHERE portfolio_id = ? AND trade_id = ? ORDER BY version DESC",
        [portfolio_id, trade_id],
    )
    return [
        ReviewVersion(
            version=int(r["version"]),
            playbook_id=r["playbook_id"],
            followed_plan=None if r["followed_plan"] is None else bool(r["followed_plan"]),
            review=r["review"],
            tags=_labels_of(r["tags_json"]),
            mistakes=_labels_of(r["mistakes_json"]),
            saved_by=r["saved_by"],
            saved_at=r["saved_at"],
        )
        for r in rows
    ]


# ---- playbooks ---------------------------------------------------------------------


def _playbook(r: sqlite3.Row) -> Playbook:
    return Playbook(
        id=r["id"],
        owner_id=r["owner_id"],
        name=r["name"],
        description=r["description"],
        archived=bool(r["archived"]),
        created_at=r["created_at"],
        updated_at=r["updated_at"],
    )


def list_playbooks(
    state: SqliteState, owner_id: str, *, include_archived: bool = False
) -> list[Playbook]:
    query = "SELECT * FROM journal_playbooks WHERE owner_id = ?"
    if not include_archived:
        query += " AND archived = 0"
    return [_playbook(r) for r in state.sql(query + " ORDER BY name, id", [owner_id])]


def get_playbook(state: SqliteState, playbook_id: str) -> Playbook | None:
    rows = state.sql("SELECT * FROM journal_playbooks WHERE id = ?", [playbook_id])
    return _playbook(rows[0]) if rows else None


def _clean_name(name: str) -> str:
    cleaned = re.sub(r"\s+", " ", name).strip()
    if not 1 <= len(cleaned) <= 60:
        raise JournalStoreError("a playbook name has 1 to 60 characters")
    return cleaned


def _taken(state: SqliteState, owner_id: str, name: str, but: str | None = None) -> bool:
    rows = state.sql(
        "SELECT id FROM journal_playbooks WHERE owner_id = ? AND name = ? AND id IS NOT ?",
        [owner_id, name, but],
    )
    return bool(rows)


def create_playbook(
    state: SqliteState, owner_id: str, *, name: str, description: str | None
) -> Playbook:
    cleaned = _clean_name(name)
    if _taken(state, owner_id, cleaned):
        raise JournalStoreError(f"you already have a playbook named {cleaned!r}")
    count = state.sql("SELECT COUNT(*) AS n FROM journal_playbooks WHERE owner_id = ?", [owner_id])
    if int(count[0]["n"]) >= MAX_PLAYBOOKS:
        raise JournalLimitError(
            f"you have {MAX_PLAYBOOKS} playbooks, the most one person keeps:"
            " archived ones count too"
        )
    pid = f"pbk_{secrets.token_hex(6)}"
    now = _now()
    state.execute(
        "INSERT INTO journal_playbooks (id, owner_id, name, description, archived, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
        [pid, owner_id, cleaned, (description or "").strip() or None, now, now],
    )
    found = get_playbook(state, pid)
    assert found is not None
    return found


def update_playbook(
    state: SqliteState,
    playbook: Playbook,
    *,
    name: str | None = None,
    description: str | None = None,
    archived: bool | None = None,
) -> Playbook:
    new_name = _clean_name(name) if name is not None else playbook.name
    if new_name != playbook.name and _taken(state, playbook.owner_id, new_name, playbook.id):
        raise JournalStoreError(f"you already have a playbook named {new_name!r}")
    new_description = (
        (description.strip() or None) if description is not None else playbook.description
    )
    new_archived = playbook.archived if archived is None else archived
    state.execute(
        "UPDATE journal_playbooks SET name = ?, description = ?, archived = ?, updated_at = ?"
        " WHERE id = ?",
        [new_name, new_description, int(new_archived), _now(), playbook.id],
    )
    found = get_playbook(state, playbook.id)
    assert found is not None
    return found


# ---- daily notes (SQLite 072, REQ-BOOKS-JRN-17) -----------------------------------

MAX_NOTE = 4000


@dataclass(frozen=True)
class DayNote:
    day: str
    plan: str | None
    review: str | None
    updated_by: str
    updated_at: str


def _note_text(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = text.strip()
    if len(cleaned) > MAX_NOTE:
        raise JournalStoreError(f"a note has at most {MAX_NOTE} characters")
    return cleaned or None


def save_day_note(
    state: SqliteState,
    portfolio_id: str,
    day: str,
    *,
    plan: str | None,
    review: str | None,
    actor: str,
) -> DayNote | None:
    """Replace the day's note; an empty plan and review remove it."""
    plan, review = _note_text(plan), _note_text(review)
    if plan is None and review is None:
        state.execute(
            "DELETE FROM journal_day_notes WHERE portfolio_id = ? AND day = ?", [portfolio_id, day]
        )
        return None
    now = _now()
    state.execute(
        "INSERT INTO journal_day_notes (portfolio_id, day, plan, review, updated_by, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (portfolio_id, day) DO UPDATE SET"
        " plan = excluded.plan, review = excluded.review, updated_by = excluded.updated_by,"
        " updated_at = excluded.updated_at",
        [portfolio_id, day, plan, review, actor, now],
    )
    return DayNote(day=day, plan=plan, review=review, updated_by=actor, updated_at=now)


def load_day_notes(
    state: SqliteState, portfolio_id: str, since: str | None = None, until: str | None = None
) -> list[DayNote]:
    sql = (
        "SELECT day, plan, review, updated_by, updated_at FROM journal_day_notes"
        " WHERE portfolio_id = ?"
    )
    params: list[object] = [portfolio_id]
    if since is not None:
        sql += " AND day >= ?"
        params.append(since)
    if until is not None:
        sql += " AND day <= ?"
        params.append(until)
    rows = state.sql(sql + " ORDER BY day", params)
    return [
        DayNote(
            day=r["day"],
            plan=r["plan"],
            review=r["review"],
            updated_by=r["updated_by"],
            updated_at=r["updated_at"],
        )
        for r in rows
    ]


# ---- review screenshots (SQLite 072, REQ-BOOKS-JRN-19) ----------------------------

MAX_IMAGES = 3
MAX_IMAGE_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class ReviewImage:
    id: str
    trade_id: int
    content_type: str
    size_bytes: int
    created_by: str
    created_at: str


def image_type(data: bytes) -> str | None:
    """The image type by its first bytes (PNG or JPEG), else ``None``.
    The type a browser sends is never trusted: an SVG could carry script."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def _image(r: sqlite3.Row) -> ReviewImage:
    return ReviewImage(
        id=r["id"],
        trade_id=int(r["trade_id"]),
        content_type=r["content_type"],
        size_bytes=int(r["size_bytes"]),
        created_by=r["created_by"],
        created_at=r["created_at"],
    )


def add_review_image(
    state: SqliteState, portfolio_id: str, trade_id: int, data: bytes, *, actor: str
) -> ReviewImage:
    kind = image_type(data)
    if kind is None:
        raise JournalStoreError("a screenshot must be a PNG or JPEG image")
    if len(data) > MAX_IMAGE_BYTES:
        raise JournalStoreError("a screenshot is at most 5 MB")
    if len(list_review_images(state, portfolio_id, trade_id)) >= MAX_IMAGES:
        raise JournalStoreError(f"a trade review holds at most {MAX_IMAGES} images")
    image_id = f"img_{secrets.token_hex(8)}"
    now = _now()
    state.execute(
        "INSERT INTO journal_review_images (id, portfolio_id, trade_id, content_type,"
        " size_bytes, data, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [image_id, portfolio_id, trade_id, kind, len(data), data, actor, now],
    )
    return ReviewImage(
        id=image_id,
        trade_id=trade_id,
        content_type=kind,
        size_bytes=len(data),
        created_by=actor,
        created_at=now,
    )


def list_review_images(
    state: SqliteState, portfolio_id: str, trade_id: int | None = None
) -> list[ReviewImage]:
    sql = (
        "SELECT id, trade_id, content_type, size_bytes, created_by, created_at"
        " FROM journal_review_images WHERE portfolio_id = ?"
    )
    params: list[object] = [portfolio_id]
    if trade_id is not None:
        sql += " AND trade_id = ?"
        params.append(trade_id)
    return [_image(r) for r in state.sql(sql + " ORDER BY created_at, rowid", params)]


def review_image_data(
    state: SqliteState, portfolio_id: str, image_id: str
) -> tuple[ReviewImage, bytes] | None:
    rows = state.sql(
        "SELECT id, trade_id, content_type, size_bytes, created_by, created_at, data"
        " FROM journal_review_images WHERE id = ? AND portfolio_id = ?",
        [image_id, portfolio_id],
    )
    if not rows:
        return None
    return _image(rows[0]), bytes(rows[0]["data"])


def delete_review_image(state: SqliteState, portfolio_id: str, image_id: str) -> bool:
    cur = state.execute(
        "DELETE FROM journal_review_images WHERE id = ? AND portfolio_id = ?",
        [image_id, portfolio_id],
    )
    return bool(cur.rowcount)


# ---- notes on a ticker or a playbook (SQLite 124, CHAT-MSG-10) ---------------------

NoteSubject = Literal["ticker", "playbook"]
#: Most notes one person keeps across every ticker and playbook (REQ-BOOKS-LIM-1).
MAX_SUBJECT_NOTES = 2000
MAX_SUBJECT_NOTE = 40_000
_TICKER = re.compile(r"^[A-Z0-9^][A-Z0-9._\-=^]{0,31}$")


@dataclass(frozen=True)
class SubjectNote:
    id: str
    subject_kind: NoteSubject
    subject: str
    body: str
    sources: tuple[dict[str, object], ...]
    as_of: str | None
    conversation_id: str | None
    message_id: int | None
    created_by: str
    created_at: str


def normalize_ticker(text: str) -> str:
    """``aapl.us`` reads as ``AAPL.US``; anything that is not a ticker is refused."""
    ticker = text.strip().upper()
    if not _TICKER.match(ticker):
        raise JournalStoreError(f"{text.strip()[:40]!r} is not a ticker, such as AAPL.US")
    return ticker


def _subject_note(r: sqlite3.Row) -> SubjectNote:
    raw = json.loads(r["sources_json"] or "[]")
    return SubjectNote(
        id=r["id"],
        subject_kind=r["subject_kind"],
        subject=r["subject"],
        body=r["body"],
        sources=tuple(s for s in raw if isinstance(s, dict)),
        as_of=r["as_of"],
        conversation_id=r["conversation_id"],
        message_id=r["message_id"],
        created_by=r["created_by"],
        created_at=r["created_at"],
    )


def add_subject_note(
    state: SqliteState,
    owner_id: str,
    kind: NoteSubject,
    subject: str,
    *,
    body: str,
    sources: Iterable[dict[str, object]] = (),
    as_of: str | None = None,
    conversation_id: str | None = None,
    message_id: int | None = None,
    actor: str,
) -> SubjectNote:
    """Add a note on a ticker or a playbook. The caller checks the playbook is the owner's."""
    text = body.strip()
    if not text:
        raise JournalStoreError("a note needs some text")
    if len(text) > MAX_SUBJECT_NOTE:
        raise JournalStoreError(f"a note has at most {MAX_SUBJECT_NOTE} characters")
    if kind == "ticker":
        subject = normalize_ticker(subject)
    held = state.sql(
        "SELECT count(*) AS n FROM journal_subject_notes WHERE owner_id = ?", [owner_id]
    )
    if int(held[0]["n"]) >= MAX_SUBJECT_NOTES:
        raise JournalLimitError(
            f"you keep at most {MAX_SUBJECT_NOTES} journal notes: delete some first"
        )
    note_id = f"jnote_{secrets.token_hex(8)}"
    now = _now()
    kept = list(sources)
    state.execute(
        "INSERT INTO journal_subject_notes (id, owner_id, subject_kind, subject, body, sources_json,"
        " as_of, conversation_id, message_id, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            note_id,
            owner_id,
            kind,
            subject,
            text,
            json.dumps(kept, separators=(",", ":")),
            as_of,
            conversation_id,
            message_id,
            actor,
            now,
        ],
    )
    return SubjectNote(
        id=note_id,
        subject_kind=kind,
        subject=subject,
        body=text,
        sources=tuple(kept),
        as_of=as_of,
        conversation_id=conversation_id,
        message_id=message_id,
        created_by=actor,
        created_at=now,
    )


def list_subject_notes(
    state: SqliteState,
    owner_id: str,
    kind: NoteSubject | None = None,
    subject: str | None = None,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[SubjectNote], int]:
    """One page of the owner's notes, newest first, on one subject when
    given, and how many there are in all."""
    where = " WHERE owner_id = ?"
    params: list[object] = [owner_id]
    if kind is not None:
        where += " AND subject_kind = ?"
        params.append(kind)
    if subject is not None:
        where += " AND subject = ?"
        params.append(subject)
    total = int(
        state.sql("SELECT COUNT(*) AS n FROM journal_subject_notes" + where, params)[0]["n"]
    )
    sql = "SELECT * FROM journal_subject_notes" + where + " ORDER BY created_at DESC, id DESC"
    page = list(params)
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        page += [limit, offset]
    rows = state.sql(sql, page)
    return [_subject_note(r) for r in rows], total


def get_subject_note(state: SqliteState, owner_id: str, note_id: str) -> SubjectNote | None:
    rows = state.sql(
        "SELECT * FROM journal_subject_notes WHERE id = ? AND owner_id = ?", [note_id, owner_id]
    )
    return _subject_note(rows[0]) if rows else None


def delete_subject_note(state: SqliteState, owner_id: str, note_id: str) -> bool:
    cur = state.execute(
        "DELETE FROM journal_subject_notes WHERE id = ? AND owner_id = ?", [note_id, owner_id]
    )
    return bool(cur.rowcount)

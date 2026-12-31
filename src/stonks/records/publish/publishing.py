"""See the exact files, publish them, withdraw them (REQ-LEAD-PUB-1).

The caller proves who asks: the app layer lets only the portfolio's own
owner in, with a fresh second factor in a browser session
(``Permission.RECORD_PUBLISH``). This module holds the rest:

- :func:`preview_files` builds the files and puts nothing anywhere;
- :func:`publish_record` publishes only files whose hash is the one the
  owner was shown. A session sealed in between changes the hash, and the
  owner looks again;
- :func:`withdraw_record` works while publishing is off for the install.

Each publish and withdraw is a row of ``record_publications``, kept for
good, written together with the files or not at all.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.records.publish.files import (
    IndexLine,
    PublicFiles,
    published_files,
    withdrawn_files,
)
from stonks.records.publish.gate import index_line_allowed, publishing_open
from stonks.records.publish.hosts import PublicHost, PublicHostError, build_host
from stonks.records.publish.page import page_words
from stonks.records.publish.privacy import check_label, privacy_problems, private_words
from stonks.records.seal import Record, RecordError, canonical, get_record, list_entries
from stonks.records.settings import PublishSettings
from stonks.records.timestamps import outside_timestamps_on
from stonks.store.state import SqliteState

#: The comparison index of a record in percent, for its sessions.
IndexLoader = Callable[[Record, list[str]], IndexLine | None]


@dataclass(frozen=True)
class Publication:
    record_id: str
    action: Literal["publish", "withdraw"]
    label: str
    files_hash: str
    address: str
    actor: str
    created_at: str

    @property
    def public(self) -> bool:
        return self.action == "publish"


def public_address(settings: PublishSettings, record_id: str) -> str:
    """Where the page is read. It carries the record's random id and
    nothing of its owner."""
    return f"{settings.base_url}/{record_id}/" if settings.base_url else ""


def publication(state: SqliteState, record_id: str) -> Publication | None:
    """The newest publish or withdraw of the record (``None``: never)."""
    rows = state.sql(
        "SELECT * FROM record_publications WHERE record_id = ? ORDER BY id DESC LIMIT 1",
        [record_id],
    )
    if not rows:
        return None
    r = rows[0]
    return Publication(
        record_id=r["record_id"],
        action=r["action"],
        label=r["label"],
        files_hash=r["files_hash"],
        address=r["address"],
        actor=r["actor"],
        created_at=r["created_at"],
    )


def _stamps(state: SqliteState, record_id: str) -> list[dict[str, Any]]:
    """The first receipt of each stamped entry."""
    out: dict[int, dict[str, Any]] = {}
    for r in state.sql(
        "SELECT seq, public_hash, service, receipt, attempted_at FROM record_timestamps"
        " WHERE record_id = ? AND ok = 1 ORDER BY seq, id",
        [record_id],
    ):
        out.setdefault(
            int(r["seq"]),
            {
                "seq": int(r["seq"]),
                "public_hash": r["public_hash"],
                "service": r["service"],
                "receipt": r["receipt"],
                "stamped_at": r["attempted_at"],
            },
        )
    return list(out.values())


def _files(state: SqliteState, record: Record, label: str, index: IndexLine | None) -> PublicFiles:
    entries = [{**e.public, "public_hash": e.public_hash} for e in list_entries(state, record.id)]
    if not entries or entries[0].get("v") == 1:
        raise RecordError(
            "this record was declared before records could be published, and its declaration"
            " names a ticker: declare a new record to publish"
        )
    try:
        return published_files(label, entries, _stamps(state, record.id), index=index)
    except ValueError as exc:
        raise RecordError(f"the sealed entries do not check out: {exc}") from exc


def preview_files(
    state: SqliteState,
    record_id: str,
    label: str,
    settings: PublishSettings,
    *,
    index: IndexLoader | None = None,
) -> PublicFiles:
    """The exact files that would be public, checked for anything private.
    The index line is built only once the data vendor's agreement is on
    record (REQ-LEAD-PUB-10)."""
    record = get_record(state, record_id)
    label = check_label(label)
    sessions = sorted({e.session for e in list_entries(state, record_id) if e.kind == "session"})
    line = index(record, sessions) if index is not None and index_line_allowed(state) else None
    files = _files(state, record, label, line)
    words = private_words(state, record)
    problems = privacy_problems(files, words, own_words=page_words())
    if settings.base_url and _named(settings.base_url, words.words["a name"]):
        problems.append("the public address carries a person's name")
    if problems:
        raise RecordError("the files hold something private: " + ", ".join(problems))
    return files


def _named(address: str, names: frozenset[str]) -> bool:
    lowered = address.lower()
    return any(len(n) >= 4 and n.lower().replace(" ", "") in lowered for n in names)


def publish_record(
    state: SqliteState,
    record_id: str,
    label: str,
    *,
    files_hash: str,
    actor: str,
    settings: PublishSettings,
    index: IndexLoader | None = None,
    host: PublicHost | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> Publication:
    """Publish exactly the files the owner saw (``files_hash``)."""
    if not publishing_open(state, settings):
        raise RecordError("publishing is off for this install")
    if not outside_timestamps_on(state, record_id):
        raise RecordError("turn outside timestamps on for this record first")
    if not _stamps(state, record_id):
        raise RecordError("the record has no outside timestamp yet: wait for the first one")
    files = preview_files(state, record_id, label, settings, index=index)
    if files.files_hash != files_hash:
        raise RecordError("the files changed since you looked: look at them again")
    return _put(
        state, record_id, "publish", check_label(label), files, actor, settings, host, clock
    )


def withdraw_record(
    state: SqliteState,
    record_id: str,
    *,
    actor: str,
    settings: PublishSettings,
    host: PublicHost | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> Publication:
    """Take the figures down. The page keeps its label, its dates and the
    word Withdrawn. Works while the install's switch is off."""
    current = publication(state, record_id)
    if current is None or not current.public:
        raise RecordError("this record is not public")
    record = get_record(state, record_id)
    sessions = [e.session for e in list_entries(state, record_id) if e.kind == "session"]
    files = withdrawn_files(
        current.label,
        start_date=record.start_date.isoformat(),
        through=max(sessions) if sessions else None,
        withdrawn_on=date.fromisoformat(iso_now(clock)[:10]),
    )
    return _put(state, record_id, "withdraw", current.label, files, actor, settings, host, clock)


def _put(
    state: SqliteState,
    record_id: str,
    action: Literal["publish", "withdraw"],
    label: str,
    files: PublicFiles,
    actor: str,
    settings: PublishSettings,
    host: PublicHost | None,
    clock: Clock,
) -> Publication:
    """The row and the files together: a host that refuses leaves no row."""
    address = public_address(settings, record_id)
    now = iso_now(clock)
    try:
        target = host or build_host(settings)
        with state.transaction():
            state.execute(
                "INSERT INTO record_publications (record_id, action, label, files_hash,"
                " files_json, address, host, actor, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    record_id,
                    action,
                    label,
                    files.files_hash,
                    canonical(files.hashes),
                    address,
                    target.name,
                    actor,
                    now,
                ],
            )
            target.put(record_id, files.as_mapping())
    except PublicHostError as exc:
        raise RecordError(str(exc)) from exc
    return Publication(record_id, action, label, files.files_hash, address, actor, now)

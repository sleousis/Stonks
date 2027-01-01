"""See the exact files, publish them, withdraw them (REQ-LEAD-PUB-1).

The caller proves who asks: the app layer lets only the portfolio's own
owner in, with a fresh second factor in a browser session
(``Permission.RECORD_PUBLISH``). This module holds the rest:

- :func:`preview_files` builds the files and puts nothing anywhere;
- :func:`publish_record` publishes only files whose hash is the one the
  owner was shown. A session sealed in between changes the hash, and the
  owner looks again;
- :func:`withdraw_record` works while publishing is off for the install;
- :func:`update_published` writes every public record again after a month
  end, whatever its result (REQ-LEAD-PUB-7). The owner agreed to that when
  they published. It never makes a record public, and it takes down what a
  person who is leaving Stonks had public.

Each publish and withdraw is a row of ``record_publications`` and each
update a row of ``record_publication_updates``, kept for good, written
together with the files or not at all.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.logging import get_logger
from stonks.records.publish.files import (
    PERSON_FOLDER,
    IndexLine,
    PublicFile,
    PublicFiles,
    person_files,
    published_files,
    withdrawn_files,
)
from stonks.records.publish.gate import index_line_allowed, publishing_open
from stonks.records.publish.hosts import PublicHost, PublicHostError, build_host
from stonks.records.publish.page import page_words
from stonks.records.publish.person import PersonRecords, person_folder, person_records
from stonks.records.publish.privacy import check_label, privacy_problems, private_words
from stonks.records.seal import (
    Record,
    RecordError,
    canonical,
    get_record,
    list_entries,
    list_records,
)
from stonks.records.settings import PublishSettings
from stonks.records.timestamps import outside_timestamps_on
from stonks.store.state import SqliteState

_log = get_logger("stonks.records.publish")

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
    #: The day the public files were last written.
    updated_at: str
    #: How many files are public.
    files: int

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
    updated = state.sql(
        "SELECT MAX(created_at) AS at FROM record_publication_updates WHERE record_id = ?",
        [record_id],
    )[0]["at"]
    return Publication(
        record_id=r["record_id"],
        action=r["action"],
        label=r["label"],
        files_hash=r["files_hash"],
        address=r["address"],
        actor=r["actor"],
        created_at=r["created_at"],
        updated_at=max(r["created_at"], updated or ""),
        files=len(json.loads(r["files_json"])),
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


def _labels(state: SqliteState) -> dict[str, str | None]:
    """The label of each public record, ``None`` for a withdrawn one."""
    return {
        r["record_id"]: r["label"] if r["action"] == "publish" else None
        for r in state.sql("SELECT record_id, action, label FROM record_publications ORDER BY id")
    }


def _files(
    state: SqliteState, record: Record, label: str, index: IndexLine | None, today: date
) -> PublicFiles:
    entries = [{**e.public, "public_hash": e.public_hash} for e in list_entries(state, record.id)]
    if not entries or entries[0].get("v") == 1:
        raise RecordError(
            "this record was declared before records could be published, and its declaration"
            " names a ticker: declare a new record to publish"
        )
    person = person_records(state, record, {**_labels(state), record.id: label}, today=today)
    try:
        return published_files(
            label, entries, _stamps(state, record.id), person=person, index=index
        )
    except ValueError as exc:
        raise RecordError(f"the sealed entries do not check out: {exc}") from exc


def preview_files(
    state: SqliteState,
    record_id: str,
    label: str,
    settings: PublishSettings,
    *,
    index: IndexLoader | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> PublicFiles:
    """The exact files that would be public, checked for anything private.
    The index line is built only once the data vendor's agreement is on
    record (REQ-LEAD-PUB-10)."""
    record = get_record(state, record_id)
    label = check_label(label)
    sessions = sorted({e.session for e in list_entries(state, record_id) if e.kind == "session"})
    line = index(record, sessions) if index is not None and index_line_allowed(state) else None
    files = _files(state, record, label, line, _today(clock))
    words = private_words(state, record)
    problems = privacy_problems(files, words, own_words=page_words())
    if settings.base_url and _named(settings.base_url, words.words["a name"]):
        problems.append("the public address carries a person's name")
    if problems:
        raise RecordError("the files hold something private: " + ", ".join(problems))
    return files


def _today(clock: Clock) -> date:
    return date.fromisoformat(iso_now(clock)[:10])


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
    files = preview_files(state, record_id, label, settings, index=index, clock=clock)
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
    today = _today(clock)
    left = withdrawn_files(
        current.label,
        start_date=record.start_date.isoformat(),
        through=max(sessions) if sessions else None,
        withdrawn_on=today,
    )
    person = person_records(state, record, {**_labels(state), record.id: None}, today=today)
    files = PublicFiles((*left.files, *_person_files(person)))
    return _put(state, record_id, "withdraw", current.label, files, actor, settings, host, clock)


def _person_files(person: PersonRecords) -> tuple[PublicFile, ...]:
    """The person's page, or none once no record of theirs is public."""
    if not person.published:
        return ()
    return tuple(PublicFile(PERSON_FOLDER + f.name, f.content) for f in person_files(person))


def _folders(state: SqliteState, record_id: str, files: PublicFiles) -> dict[str, dict[str, bytes]]:
    return files.folders(record_id, person_folder(state, get_record(state, record_id)))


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
            target.put(_folders(state, record_id, files))
    except PublicHostError as exc:
        raise RecordError(str(exc)) from exc
    return Publication(
        record_id, action, label, files.files_hash, address, actor, now, now, len(files.files)
    )


# ---- after each month end (REQ-LEAD-PUB-7) ----------------------------------------------


@dataclass(frozen=True)
class UpdateRun:
    updated: int = 0
    failed: int = 0
    #: Records of people who are leaving Stonks, taken down.
    taken_down: int = 0
    #: Public records that wait for the month to end.
    waiting: int = 0
    #: Why no record was updated, when publishing is off.
    reason: str | None = None


def update_published(
    state: SqliteState,
    settings: PublishSettings,
    *,
    index: IndexLoader | None = None,
    host: PublicHost | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> UpdateRun:
    """Write each public record again once per month, after the month end,
    whatever the result. A record that fails is tried again on the next run,
    and its page says by itself when it is out of date."""
    leaving = _leaving(state)
    public = [
        (r, p)
        for r in list_records(state)
        if (p := publication(state, r.id)) and (p.public or r.id in leaving)
    ]
    updated = failed = taken_down = waiting = 0
    is_open = publishing_open(state, settings)
    month = _today(clock).replace(day=1).isoformat()
    for record, current in public:
        try:
            if record.id in leaving:
                if current.files:  # else it is already down
                    _put(state, record.id, "withdraw", current.label, PublicFiles(()),
                         "system:account_deletion", settings, host, clock)  # fmt: skip
                    taken_down += 1
            elif not is_open:
                continue
            elif current.updated_at[:10] >= month:
                waiting += 1
            else:
                _update(state, current, settings, index, host, clock)
                updated += 1
        except (RecordError, PublicHostError) as exc:
            failed += 1
            _log.warning("records.public_update_failed", record_id=record.id, error=str(exc))
    reason = None if is_open or not public else "publishing is off for this install"
    return UpdateRun(updated, failed, taken_down, waiting, reason)


def _leaving(state: SqliteState) -> set[str]:
    """The records of people whose account is deleted or about to be. Their
    public files go, the label too."""
    return {
        r["id"]
        for r in state.sql(
            "SELECT r.id FROM records r JOIN portfolios p ON p.id = r.portfolio_id"
            " JOIN users u ON u.id = p.owner_id"
            " WHERE u.deleted_at IS NOT NULL OR u.deletion_due_at IS NOT NULL"
        )
    }


def _update(
    state: SqliteState,
    current: Publication,
    settings: PublishSettings,
    index: IndexLoader | None,
    host: PublicHost | None,
    clock: Clock,
) -> None:
    record_id = current.record_id
    files = preview_files(state, record_id, current.label, settings, index=index, clock=clock)
    target = host or build_host(settings)
    with state.transaction():
        state.execute(
            "INSERT INTO record_publication_updates (record_id, files_hash, files_json,"
            " created_at) VALUES (?, ?, ?, ?)",
            [record_id, files.files_hash, canonical(files.hashes), iso_now(clock)],
        )
        target.put(_folders(state, record_id, files))

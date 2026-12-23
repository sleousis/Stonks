"""The install's publish switch (REQ-LEAD-PUB-10).

Off until an admin turns it on, and that is refused while anything on
:func:`switch_blockers` stands: a passed legal check on public results
recorded with its date, outside timestamps on for at least one record, and
a public host and address set up. The switch counts only while all of them
still hold (:func:`publishing_open`), so a later failed legal check closes
publishing by itself.

An index line needs its own record: the data vendor's written agreement
with its date (:func:`index_line_allowed`). Every check and every change of
the switch is a new row and is kept for good.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.records.publish.hosts import PublicHostError, build_host
from stonks.records.seal import RecordError, list_records
from stonks.records.settings import PublishSettings
from stonks.records.timestamps import outside_timestamps_on
from stonks.store.state import SqliteState

CheckKind = Literal["legal_check", "data_agreement"]
BlockerCode = Literal["legal_check", "outside_timestamps", "host", "address"]


@dataclass(frozen=True)
class PublishCheck:
    kind: CheckKind
    done_on: date
    passed: bool
    note: str
    actor: str
    created_at: str


@dataclass(frozen=True)
class Blocker:
    """One thing that keeps the switch off, as a code and a sentence."""

    code: BlockerCode
    text: str


def record_check(
    state: SqliteState,
    kind: CheckKind,
    *,
    done_on: date,
    passed: bool,
    note: str,
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> PublishCheck:
    """Record the date and outcome of a legal check or of the data
    vendor's written agreement. The newest row of a kind counts."""
    now = iso_now(clock)
    # the day may have begun already where the person lives (UTC+14 at most)
    if done_on > (datetime.fromisoformat(now) + timedelta(hours=14)).date():
        raise RecordError("the day of the check is in the future")
    if not note.strip():
        raise RecordError("say who gave the answer and where it is kept")
    state.execute(
        "INSERT INTO record_publish_checks (kind, done_on, passed, note, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [kind, done_on.isoformat(), 1 if passed else 0, note.strip(), actor, now],
    )
    return PublishCheck(kind, done_on, passed, note.strip(), actor, now)


def latest_check(state: SqliteState, kind: CheckKind) -> PublishCheck | None:
    rows = state.sql(
        "SELECT * FROM record_publish_checks WHERE kind = ? ORDER BY id DESC LIMIT 1", [kind]
    )
    if not rows:
        return None
    r = rows[0]
    return PublishCheck(
        kind=kind,
        done_on=date.fromisoformat(r["done_on"]),
        passed=bool(r["passed"]),
        note=r["note"],
        actor=r["actor"],
        created_at=r["created_at"],
    )


def _passed(state: SqliteState, kind: CheckKind) -> bool:
    check = latest_check(state, kind)
    return check is not None and check.passed


def switch_blockers(state: SqliteState, settings: PublishSettings) -> list[Blocker]:
    """What still keeps publishing off, in the order to clear it."""
    out: list[Blocker] = []
    if not _passed(state, "legal_check"):
        out.append(
            Blocker("legal_check", "no passed legal check on public results is recorded yet")
        )
    if not any(outside_timestamps_on(state, r.id) for r in list_records(state)):
        out.append(Blocker("outside_timestamps", "no record has outside timestamps on"))
    try:
        build_host(settings)
    except PublicHostError as exc:
        out.append(Blocker("host", str(exc)))
    if not settings.base_url:
        out.append(Blocker("address", "no public address is set ([records.publish] base_url)"))
    return out


def set_publish_switch(
    state: SqliteState,
    *,
    on: bool,
    actor: str,
    settings: PublishSettings,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Turn the install's publish switch. On is refused while a blocker
    stands. Off always works. It stops new files and takes none away: each
    owner withdraws their own record."""
    if on and (blockers := switch_blockers(state, settings)):
        raise RecordError("publishing stays off: " + ", ".join(b.text for b in blockers))
    state.execute(
        "INSERT INTO record_publish_switches (enabled, actor, created_at) VALUES (?, ?, ?)",
        [1 if on else 0, actor, iso_now(clock)],
    )


def switch_on(state: SqliteState) -> bool:
    rows = state.sql("SELECT enabled FROM record_publish_switches ORDER BY id DESC LIMIT 1")
    return bool(rows) and bool(rows[0]["enabled"])


def publishing_open(state: SqliteState, settings: PublishSettings) -> bool:
    """The switch is on and everything it waited for still holds."""
    return switch_on(state) and not switch_blockers(state, settings)


def index_line_allowed(state: SqliteState) -> bool:
    """The data vendor agreed in writing that index data may be shown."""
    return _passed(state, "data_agreement")

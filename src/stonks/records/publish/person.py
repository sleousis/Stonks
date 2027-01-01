"""The public count of every record one person declared (REQ-LEAD-PUB-6).

A page per record would let someone show only the winner. So each public
record links to one more page, which counts all the records its owner
declared in this install: running, stopped, losing, public, withdrawn and
never published. Only a public record is named, by the label its owner
gave it, and the page never says who the owner is.

The page goes with the first public record and is taken away with the
last one. Its address is worked out from a secret of the person's first
record, so it says nothing and stays the same.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from stonks.records.publish.files import Money, build_public_record
from stonks.records.seal import Record, list_entries, list_records, sha256
from stonks.store.state import SqliteState

#: A record with no new session for this many days counts as stopped.
STOPPED_AFTER_DAYS = 35

State = Literal["published", "not_published", "withdrawn"]


@dataclass(frozen=True)
class DeclaredRecord:
    record: str
    state: State
    money: Money
    stopped: bool
    #: Its result after costs is below zero.
    losing: bool
    #: Only for a public record.
    label: str | None = None


@dataclass(frozen=True)
class PersonRecords:
    slug: str
    records: tuple[DeclaredRecord, ...]
    updated_on: date

    @property
    def published(self) -> tuple[DeclaredRecord, ...]:
        return tuple(r for r in self.records if r.state == "published")

    @property
    def counts(self) -> dict[str, int]:
        every = self.records
        return {
            "declared": len(every),
            "running": sum(1 for r in every if not r.stopped),
            "stopped": sum(1 for r in every if r.stopped),
            "losing": sum(1 for r in every if r.losing),
            "published": len(self.published),
            "not_published": sum(1 for r in every if r.state == "not_published"),
            "withdrawn": sum(1 for r in every if r.state == "withdrawn"),
        }

    def as_json(self) -> dict[str, Any]:
        return {
            "updated_on": self.updated_on.isoformat(),
            "counts": self.counts,
            "published": [
                {
                    "record": r.record,
                    "label": r.label,
                    "money": r.money,
                    "stopped": r.stopped,
                    "losing": r.losing,
                }
                for r in self.published
            ],
        }


def person_records(
    state: SqliteState,
    record: Record,
    labels: Mapping[str, str | None],
    *,
    today: date,
) -> PersonRecords:
    """Every record of the owner of ``record``. ``labels`` holds each record
    that was ever published: its label while it is public, ``None`` once it
    is withdrawn."""
    portfolios, own = _own(state, record)
    found = []
    for r in own:
        entries = [e.public for e in list_entries(state, r.id)]
        figures = build_public_record("", entries, stamped_seq=None, updated_on=today)
        last = max((e["session"] for e in entries if e["kind"] == "session"), default=None)
        since = date.fromisoformat(last) if last else r.start_date
        label = labels.get(r.id)
        found.append(
            DeclaredRecord(
                record=r.id,
                state="published" if label else "withdrawn" if r.id in labels else "not_published",
                money=figures.money,
                stopped=portfolios[r.portfolio_id] == "archived"
                or today - since > timedelta(days=STOPPED_AFTER_DAYS),
                losing=(figures.result_pct or 0.0) < 0.0,
                label=label,
            )
        )
    return PersonRecords(slug=_slug(state, own[0].id), records=tuple(found), updated_on=today)


def _own(state: SqliteState, record: Record) -> tuple[dict[str, str], list[Record]]:
    """``{portfolio: status}`` of the record's owner and all their records,
    oldest first."""
    portfolios = {
        r["id"]: r["status"]
        for r in state.sql(
            "SELECT id, status FROM portfolios WHERE owner_id ="
            " (SELECT owner_id FROM portfolios WHERE id = ?)",
            [record.portfolio_id],
        )
    }
    return portfolios, [r for r in list_records(state) if r.portfolio_id in portfolios]


def person_folder(state: SqliteState, record: Record) -> str:
    """The public folder of the page of the record's owner."""
    return _slug(state, _own(state, record)[1][0].id)


def _slug(state: SqliteState, first_record: str) -> str:
    [row] = state.sql(
        "SELECT salt FROM record_private WHERE record_id = ? AND seq = 0", [first_record]
    )
    return "person_" + sha256(f"person:{row['salt']}")[:16]

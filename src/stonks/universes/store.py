"""Lake persistence for universe definitions, index histories and the
membership rows a refresh writes (migrations 015 and 016)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import pandas as pd

from stonks.core.text import capped
from stonks.store.queries import fetch_scalar
from stonks.universes.base import (
    EARLIEST,
    IndexChange,
    IndexHistory,
    MembershipSpan,
    UniverseDefinition,
)
from stonks.universes.membership_audit import MemberDiff

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

_DEF_COLS = (
    "id",
    "kind",
    "name",
    "description",
    "spec_json",
    "created_at",
    "updated_at",
    "refreshed_at",
    "member_count",
)


#: Longest stored reason for a failed refresh.
MAX_REFRESH_ERROR = 300


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _to_date(value: Any) -> date | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return pd.Timestamp(value).date()


def _to_datetime(value: Any) -> datetime | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return pd.Timestamp(value).to_pydatetime()


class UniverseStore:
    """Reads and writes on an open lake. Writers that must be atomic
    together are wrapped in ``lake.transaction()`` by the caller."""

    def __init__(self, lake: DuckDBLake) -> None:
        self._lake = lake

    # ---- definitions -----------------------------------------------------------

    def save(self, definition: UniverseDefinition) -> UniverseDefinition:
        """Create or replace a definition. The spec is validated first;
        ``created_at`` survives a replace, the refresh fields are kept. A
        changed kind or spec forgets :meth:`rebalanced_through`, so a changed
        rule is evaluated again from its start; a new name or description
        keeps it."""
        definition.validated()
        now = _now()
        self._lake.con.execute(
            """
            INSERT INTO universe_definitions
                   (id, kind, name, description, spec_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                   kind = EXCLUDED.kind, name = EXCLUDED.name,
                   description = EXCLUDED.description, spec_json = EXCLUDED.spec_json,
                   updated_at = EXCLUDED.updated_at,
                   rebalanced_through = CASE
                       WHEN universe_definitions.kind = EXCLUDED.kind
                        AND universe_definitions.spec_json = EXCLUDED.spec_json
                       THEN universe_definitions.rebalanced_through END
            """,
            [
                definition.id,
                definition.kind,
                definition.name,
                definition.description,
                json.dumps(definition.spec, sort_keys=True, default=str),
                now,
                now,
            ],
        )
        return self.get(definition.id)

    def get(self, universe_id: str) -> UniverseDefinition:
        row = self._lake.con.execute(
            f"SELECT {', '.join(_DEF_COLS)} FROM universe_definitions WHERE id = ?",
            [universe_id],
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown universe {universe_id!r}")
        return self._definition(row)

    def exists(self, universe_id: str) -> bool:
        row = self._lake.con.execute(
            "SELECT 1 FROM universe_definitions WHERE id = ?", [universe_id]
        ).fetchone()
        return row is not None

    def list(self) -> list[UniverseDefinition]:
        rows = self._lake.con.execute(
            f"SELECT {', '.join(_DEF_COLS)} FROM universe_definitions ORDER BY id"
        ).fetchall()
        return [self._definition(r) for r in rows]

    def delete(self, universe_id: str) -> None:
        """Drop the definition and its membership rows."""
        self.get(universe_id)
        with self._lake.transaction():
            self._lake.con.execute(
                "DELETE FROM universe_membership WHERE universe_id = ?", [universe_id]
            )
            self._lake.con.execute("DELETE FROM universe_definitions WHERE id = ?", [universe_id])
            self._clear_failure(universe_id)

    def mark_refreshed(self, universe_id: str, member_count: int) -> None:
        self._lake.con.execute(
            "UPDATE universe_definitions SET refreshed_at = ?, member_count = ? WHERE id = ?",
            [_now(), member_count, universe_id],
        )
        self._clear_failure(universe_id)

    def set_rebalanced_through(self, universe_id: str, day: date | None) -> None:
        """Record the last rebalance date the stored members were evaluated
        on (``None``: evaluate from the start next time)."""
        self._lake.con.execute(
            "UPDATE universe_definitions SET rebalanced_through = ? WHERE id = ?",
            [day, universe_id],
        )

    def rebalanced_through(self, universe_id: str) -> date | None:
        """The last rebalance date the stored members of an open-ended rule
        universe were evaluated on, or ``None``."""
        return _to_date(
            fetch_scalar(
                self._lake.con,
                "SELECT rebalanced_through FROM universe_definitions WHERE id = ?",
                [universe_id],
            )
        )

    def membership(self, universe_id: str) -> list[MembershipSpan]:
        """Every stored span of ``universe_id``."""
        rows = self._lake.con.execute(
            "SELECT ticker, start_date, end_date FROM universe_membership WHERE universe_id = ?",
            [universe_id],
        ).fetchall()
        return [MembershipSpan(r[0], _to_date(r[1]) or EARLIEST, _to_date(r[2])) for r in rows]

    # ---- refreshes that did not finish (REQ-UNIV-SET-25) -------------------------

    def mark_refresh_failed(self, universe_id: str, error: str) -> None:
        """Record that the last refresh did not finish, and why. The next
        good refresh clears it (:meth:`mark_refreshed`)."""
        self._lake.con.execute(
            """
            INSERT INTO universe_refresh_failures VALUES (?, ?, ?)
            ON CONFLICT (universe_id) DO UPDATE SET
                   failed_at = EXCLUDED.failed_at, error = EXCLUDED.error
            """,
            [universe_id, _now(), capped(error, MAX_REFRESH_ERROR)],
        )

    def refresh_failures(self) -> dict[str, tuple[datetime, str]]:
        """``{universe_id: (failed_at, error)}`` for every universe whose
        last refresh did not finish."""
        rows = self._lake.con.execute(
            "SELECT universe_id, failed_at, error FROM universe_refresh_failures"
        ).fetchall()
        return {r[0]: (r[1], r[2]) for r in rows}

    def _clear_failure(self, universe_id: str) -> None:
        self._lake.con.execute(
            "DELETE FROM universe_refresh_failures WHERE universe_id = ?", [universe_id]
        )

    @staticmethod
    def _definition(row: tuple) -> UniverseDefinition:
        rec = dict(zip(_DEF_COLS, row, strict=True))
        return UniverseDefinition(
            id=rec["id"],
            kind=rec["kind"],
            name=rec["name"],
            description=rec["description"],
            spec=json.loads(rec["spec_json"]),
            created_at=_to_datetime(rec["created_at"]),
            updated_at=_to_datetime(rec["updated_at"]),
            refreshed_at=_to_datetime(rec["refreshed_at"]),
            member_count=rec["member_count"],
        )

    # ---- membership ------------------------------------------------------------

    def replace_membership(self, universe_id: str, spans: list[MembershipSpan]) -> int:
        """Make ``spans`` the universe's only membership rows. Spans that
        share a start day for one ticker are merged (the longest wins)."""
        merged: dict[tuple[str, date], date | None] = {}
        for s in spans:
            key = (s.ticker, s.start_date)
            if key in merged:
                old = merged[key]
                merged[key] = None if old is None or s.end_date is None else max(old, s.end_date)
            else:
                merged[key] = s.end_date
        with self._lake.transaction():
            self._lake.con.execute(
                "DELETE FROM universe_membership WHERE universe_id = ?", [universe_id]
            )
            if merged:
                self._lake.upsert_universe_membership(
                    pd.DataFrame(
                        [
                            {
                                "universe_id": universe_id,
                                "ticker": t,
                                "start_date": start,
                                "end_date": end,
                            }
                            for (t, start), end in merged.items()
                        ]
                    )
                )
        return len(merged)

    def first_dated_change(self, universe_id: str) -> date | None:
        """The earliest day a member joined or left, ``None`` when every
        span runs from the start and is still open (a plain list)."""
        row = self._lake.con.execute(
            """
            SELECT min(d) FROM (
              SELECT start_date AS d FROM universe_membership
               WHERE universe_id = ? AND start_date > ?
              UNION ALL
              SELECT end_date FROM universe_membership
               WHERE universe_id = ? AND end_date IS NOT NULL
            )
            """,
            [universe_id, EARLIEST, universe_id],
        ).fetchone()
        return _to_date(row[0]) if row else None

    def members_on_days(self, universe_id: str, days: list[date]) -> dict[date, int]:
        """Distinct members on each of ``days``, in one query."""
        if not days:
            return {}
        rows = self._lake.con.execute(
            """
            SELECT s.d, count(DISTINCT m.ticker)
              FROM (SELECT unnest(?::DATE[]) AS d) s
              LEFT JOIN universe_membership m
                ON m.universe_id = ? AND m.start_date <= s.d
               AND (m.end_date IS NULL OR m.end_date > s.d)
             GROUP BY s.d
            """,
            [days, universe_id],
        ).fetchall()
        found = {_to_date(r[0]): int(r[1]) for r in rows}
        return {d: found.get(d, 0) for d in days}

    def membership_history(
        self, universe_id: str, *, ticker: str | None = None, limit: int, offset: int = 0
    ) -> tuple[list[MembershipSpan], int]:
        """One page of the universe's spans, latest change first (the end
        of a closed span, else its start), plus the total. ``ticker``
        keeps tickers that contain it, ignoring case."""
        where, params = ["universe_id = ?"], [universe_id]
        if ticker:
            where.append("upper(ticker) LIKE ?")
            params.append(f"%{ticker.upper()}%")
        clause = " AND ".join(where)
        con = self._lake.con
        counted = con.execute(
            f"SELECT count(*) FROM universe_membership WHERE {clause}", params
        ).fetchone()
        total = counted[0] if counted else 0
        rows = con.execute(
            f"""
            SELECT ticker, start_date, end_date FROM universe_membership WHERE {clause}
             ORDER BY COALESCE(end_date, start_date) DESC, ticker, start_date DESC
             LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        spans = [MembershipSpan(r[0], _to_date(r[1]) or EARLIEST, _to_date(r[2])) for r in rows]
        return spans, int(total)

    def exchanges(self) -> list[tuple[str, int, int]]:
        """``(exchange, instruments, listed)`` for every exchange the lake's
        instruments name, by code. ``listed`` leaves out delisted names."""
        rows = self._lake.con.execute(
            """
            SELECT exchange, count(*), count(*) FILTER (WHERE NOT coalesce(is_delisted, false))
              FROM instruments WHERE exchange IS NOT NULL AND exchange <> ''
             GROUP BY exchange ORDER BY exchange
            """
        ).fetchall()
        return [(r[0], int(r[1]), int(r[2])) for r in rows]

    # ---- index histories -------------------------------------------------------

    def save_index_history(self, history: IndexHistory) -> MemberDiff:
        """Store a snapshot (replacing that day's snapshot) and upsert the
        changes. Changes already stored stay. Returns how the latest
        snapshot's constituents changed (REQ-DATA-UNI-10).

        Each table takes one set-based statement: a row at a time held the
        lake writer for 10 ms a row."""
        con = self._lake.con
        with self._lake.transaction():
            before = self.index_history(history.index_id)
            if history.as_of is not None:
                con.execute(
                    "DELETE FROM index_constituent_snapshots WHERE index_id = ? AND as_of = ?",
                    [history.index_id, history.as_of],
                )
                members = list(dict.fromkeys(history.constituents))
                con.execute(
                    "INSERT INTO index_constituent_snapshots SELECT ?, ?, unnest(?::VARCHAR[]), ?",
                    [history.index_id, history.as_of, members, history.source],
                )
            changes = list(dict.fromkeys(history.changes))
            if changes:
                con.execute(
                    """
                    INSERT INTO index_constituent_changes
                    SELECT ?, unnest(?::VARCHAR[]), unnest(?::DATE[]), unnest(?::VARCHAR[]), ?
                    ON CONFLICT DO UPDATE SET source = EXCLUDED.source
                    """,
                    [
                        history.index_id,
                        [c.ticker for c in changes],
                        [c.change_date for c in changes],
                        [c.action for c in changes],
                        history.source,
                    ],
                )
            after = self.index_history(history.index_id)
        return MemberDiff.between(
            before.constituents if before else (), after.constituents if after else ()
        )

    def delete_index_day(self, index_id: str, day: date) -> int:
        """Remove the snapshot dated ``day`` and the changes dated ``day``
        of ``index_id``. Returns how many rows went."""
        con = self._lake.con
        with self._lake.transaction():
            gone = 0
            for table, column in (
                ("index_constituent_snapshots", "as_of"),
                ("index_constituent_changes", "change_date"),
            ):
                found = fetch_scalar(
                    con,
                    f"SELECT count(*) FROM {table} WHERE index_id = ? AND {column} = ?",
                    [index_id, day],
                )
                if found:
                    con.execute(
                        f"DELETE FROM {table} WHERE index_id = ? AND {column} = ?", [index_id, day]
                    )
                    gone += int(found)
        return gone

    def index_history(self, index_id: str) -> IndexHistory | None:
        """The latest snapshot plus every change of ``index_id``; ``None``
        when nothing is stored."""
        con = self._lake.con
        latest = fetch_scalar(
            con, "SELECT MAX(as_of) FROM index_constituent_snapshots WHERE index_id = ?", [index_id]
        )
        constituents: tuple[str, ...] = ()
        source = None
        if latest is not None:
            rows = con.execute(
                """
                SELECT ticker, source FROM index_constituent_snapshots
                 WHERE index_id = ? AND as_of = ? ORDER BY ticker
                """,
                [index_id, latest],
            ).fetchall()
            constituents = tuple(r[0] for r in rows)
            source = rows[0][1] if rows else None
        changes = con.execute(
            """
            SELECT ticker, change_date, action, source FROM index_constituent_changes
             WHERE index_id = ? ORDER BY change_date DESC, action, ticker
            """,
            [index_id],
        ).fetchall()
        if latest is None and not changes:
            return None
        if source is None and changes:
            source = changes[0][3]
        return IndexHistory(
            index_id=index_id,
            as_of=_to_date(latest),
            constituents=constituents,
            changes=tuple(IndexChange(r[0], _to_date(r[1]), r[2]) for r in changes),
            source=source,
        )

    def index_ids(self) -> list[str]:
        rows = self._lake.con.execute(
            """
            SELECT index_id FROM index_constituent_snapshots
            UNION SELECT index_id FROM index_constituent_changes ORDER BY 1
            """
        ).fetchall()
        return [r[0] for r in rows]

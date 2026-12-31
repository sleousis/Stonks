"""The rentals table (state migration 183)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.store.state import SqliteState


@dataclass(frozen=True)
class Rental:
    id: str
    #: The lab job the machine was rented for.
    run_id: str
    provider: str
    offer: str
    hour_eur: float
    tax_rate: float
    reserved_hours: int
    reserved_eur: float
    started_at: datetime
    delete_at: datetime
    machine_id: str | None
    token_id: str | None
    ended_at: datetime | None
    cost_eur: float | None
    end_reason: str | None

    @property
    def is_open(self) -> bool:
        return self.ended_at is None


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def _rental(row: Any) -> Rental:
    values = dict(row)
    for name in ("started_at", "delete_at", "ended_at"):
        if values[name] is not None:
            values[name] = datetime.fromisoformat(values[name])
    return Rental(**values)


def reserve(state: SqliteState, rental: Rental) -> None:
    state.execute(
        "INSERT INTO rented_machines (id, run_id, provider, offer, hour_eur, tax_rate,"
        " reserved_hours, reserved_eur, started_at, delete_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            rental.id,
            rental.run_id,
            rental.provider,
            rental.offer,
            rental.hour_eur,
            rental.tax_rate,
            rental.reserved_hours,
            rental.reserved_eur,
            _iso(rental.started_at),
            _iso(rental.delete_at),
        ],
    )


def attach(state: SqliteState, rental_id: str, **ids: str) -> None:
    for column in ("machine_id", "token_id"):
        if column in ids:
            state.execute(
                f"UPDATE rented_machines SET {column} = ? WHERE id = ?", [ids[column], rental_id]
            )


def close(
    state: SqliteState, rental_id: str, *, at: datetime, cost_eur: float, reason: str
) -> None:
    """End a rental once. A second end changes nothing."""
    state.execute(
        "UPDATE rented_machines SET ended_at = ?, cost_eur = ?, end_reason = ?"
        " WHERE id = ? AND ended_at IS NULL",
        [_iso(at), cost_eur, reason, rental_id],
    )


def get(state: SqliteState, rental_id: str) -> Rental | None:
    rows = state.sql("SELECT * FROM rented_machines WHERE id = ?", [rental_id])
    return _rental(rows[0]) if rows else None


def rentals(state: SqliteState, *, open_only: bool = False) -> list[Rental]:
    where = " WHERE ended_at IS NULL" if open_only else ""
    return [
        _rental(r)
        for r in state.sql(f"SELECT * FROM rented_machines{where} ORDER BY started_at, id")
    ]


def committed_eur(state: SqliteState, since: datetime) -> float:
    """Money spent or held since ``since``: the bill of an ended rental, all
    reserved hours of an open one (also one that began before)."""
    row = state.sql(
        "SELECT COALESCE(SUM(COALESCE(cost_eur, reserved_eur)), 0) AS eur FROM rented_machines"
        " WHERE started_at >= ? OR ended_at IS NULL",
        [_iso(since)],
    )[0]
    return float(row["eur"])

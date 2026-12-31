"""The quarterly controls review (owner decision PORT8, REQ-PORT-PRE-12).

Once a quarter the admins review the risk controls: every limit in force
with its value and its last change, the halts that tripped in the quarter,
the kill switch drill, the newest restore test and the soak summary of
each portfolio that trades real money (business continuity, REQ-OPS-XC-11). An admin signs the review off in the console;
the sign-off keeps the checklist as it read then (``controls_reviews``,
append-only). Nothing blocks when a review is late: the reminder is only a
notification.

- :func:`quarter_of` and :func:`quarter_bounds` name and bound a quarter;
- :func:`build_checklist` reads the checklist for a quarter;
- :func:`sign_off` records a sign-off;
- :func:`send_reminder` tells every admin once per quarter while the
  quarter is not signed off (the ``controls_review`` job).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.controls_review")

TABLE = "controls_reviews"
#: How old the newest passing drill may be and still count for the quarter.
DRILL_MAX_AGE_DAYS = 92
#: How old the newest passing restore test may be and still count. The
#: ``restore_drill`` job runs one a month (REQ-OPS-BAK-12).
RESTORE_MAX_AGE_DAYS = 92
#: Trading days of each real-money book's soak summary: about a quarter.
SOAK_DAYS = 63


@dataclass(frozen=True)
class LimitLine:
    key: str
    label: str
    value: Any
    #: The TOML value, when an override changed it.
    default: Any
    updated_at: str | None = None
    updated_by: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class TripLine:
    id: int
    kind: str
    scope: str
    target: str
    tripped_at: str
    cleared_at: str | None


@dataclass(frozen=True)
class DrillLine:
    ran_at: str
    ran_by: str
    passed: bool


@dataclass(frozen=True)
class RestoreLine:
    """The newest restore test (``drills.jsonl``, REQ-OPS-BAK-12)."""

    ran_at: str
    ok: bool
    #: ``offsite`` (the bucket) or ``local`` (the newest local backup).
    source: str
    duration_seconds: float
    within_rto: bool


@dataclass(frozen=True)
class SoakLine:
    """One real-money portfolio's soak summary over the quarter."""

    portfolio_id: str
    #: The portfolio's name, as people know it.
    name: str
    days_observed: int
    orders: int
    rejected: int
    unknown: int
    findings: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class SignOff:
    id: int
    quarter: str
    signed_off_by: str
    signed_off_at: str
    notes: str


@dataclass(frozen=True)
class Checklist:
    quarter: str
    starts: date
    ends: date
    #: The risk layer is on (``production.risk.enabled``).
    risk_enabled: bool
    limits: list[LimitLine] = field(default_factory=list)
    trips: list[TripLine] = field(default_factory=list)
    #: The newest kill switch drill, any result; ``None``: never run.
    last_drill: DrillLine | None = None
    #: A drill passed within :data:`DRILL_MAX_AGE_DAYS` of the quarter's end.
    drill_current: bool = False
    #: The newest restore test, any result; ``None``: never run here.
    last_restore: RestoreLine | None = None
    #: A restore test passed within :data:`RESTORE_MAX_AGE_DAYS` of the end.
    restore_current: bool = False
    #: The soak summary of each portfolio that trades real money.
    live_books: list[SoakLine] = field(default_factory=list[SoakLine])
    signed_off: SignOff | None = None

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["starts"] = self.starts.isoformat()
        out["ends"] = self.ends.isoformat()
        return out


def quarter_of(day: date) -> str:
    return f"{day.year}-Q{(day.month - 1) // 3 + 1}"


def quarter_bounds(quarter: str) -> tuple[date, date]:
    """The first and last day of ``YYYY-Qn``."""
    try:
        year_text, q_text = quarter.split("-Q")
        year, q = int(year_text), int(q_text)
    except ValueError:
        raise ValueError(f"a quarter reads like 2026-Q4, not {quarter!r}") from None
    if not 1 <= q <= 4:
        raise ValueError(f"a quarter reads like 2026-Q4, not {quarter!r}")
    start = date(year, 3 * q - 2, 1)
    end = date(year + 1, 1, 1) if q == 4 else date(year, 3 * q + 1, 1)
    return start, date.fromordinal(end.toordinal() - 1)


def reviews_enabled(state: SqliteState) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE])
    return bool(rows)


def _table(state: SqliteState, name: str) -> bool:
    return bool(state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name]))


def _limits(state: SqliteState, base: Any) -> tuple[bool, list[LimitLine]]:
    from stonks.config_overrides import (
        OverrideStore,
        apply_overrides,
        editable_settings,
        read_value,
    )

    rows = {r.key: r for r in OverrideStore(state).rows()}
    effective, problems = apply_overrides(base, {k: r.value for k, r in rows.items()})
    out: list[LimitLine] = []
    for entry in editable_settings(base):
        if entry.group != "risk":
            continue
        row = rows.get(entry.key) if entry.key not in problems else None
        out.append(
            LimitLine(
                key=entry.key,
                label=entry.label,
                value=read_value(effective, entry.key),
                default=read_value(base, entry.key),
                updated_at=row.updated_at if row else None,
                updated_by=row.updated_by if row else None,
                reason=row.reason if row else None,
            )
        )
    return bool(read_value(effective, "production.risk.enabled")), out


def _trips(state: SqliteState, starts: date, ends: date) -> list[TripLine]:
    if not _table(state, "risk_halts"):
        return []
    rows = state.sql(
        "SELECT id, kind, scope, user_id, portfolio_id, tripped_at, cleared_at FROM risk_halts"
        " WHERE substr(tripped_at, 1, 10) BETWEEN ? AND ? ORDER BY id",
        [starts.isoformat(), ends.isoformat()],
    )
    return [
        TripLine(
            id=int(r["id"]),
            kind=r["kind"],
            scope=r["scope"],
            target=r["portfolio_id"] or r["user_id"] or "every portfolio",
            tripped_at=r["tripped_at"],
            cleared_at=r["cleared_at"],
        )
        for r in rows
    ]


def _drill(state: SqliteState, ends: date) -> tuple[DrillLine | None, bool]:
    if not _table(state, "kill_switch_drills"):
        return None, False
    from stonks.production.drills import ROUTE_DRILL_PREFIX

    # a passed route drill only timed cancels, so it does not count (`latest_drill`)
    rows = state.sql(
        "SELECT ran_at, ran_by, passed FROM kill_switch_drills"
        " WHERE NOT (passed = 1 AND broker LIKE ?) ORDER BY ran_at DESC",
        [f"{ROUTE_DRILL_PREFIX}%"],
    )
    if not rows:
        return None, False
    last = DrillLine(
        ran_at=rows[0]["ran_at"], ran_by=rows[0]["ran_by"], passed=bool(rows[0]["passed"])
    )
    current = False
    for r in rows:
        if not r["passed"]:
            continue
        ran = datetime.fromisoformat(r["ran_at"]).date()
        current = 0 <= (ends - ran).days <= DRILL_MAX_AGE_DAYS
        break
    return last, current


def _restore(settings: Any, ends: date) -> tuple[RestoreLine | None, bool]:
    """The newest restore test and whether one passed recently enough. A
    missing or unreadable log reads as never run (P49: never crash)."""
    from stonks.ops.offsite.service import read_drills

    try:
        rows = read_drills(settings, limit=50)
    except Exception as exc:
        _log.warning("controls_review.restore_unread", error=str(exc))
        return None, False
    lines: list[RestoreLine] = []
    for r in rows:
        try:
            lines.append(
                RestoreLine(
                    ran_at=str(r["started_at"]),
                    ok=bool(r["ok"]),
                    source=str(r.get("source", "offsite")),
                    duration_seconds=float(r.get("duration_seconds", 0.0)),
                    within_rto=bool(r.get("within_rto", False)),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not lines:
        return None, False
    current = False
    for line in lines:
        if not line.ok:
            continue
        try:
            ran = datetime.fromisoformat(line.ran_at).date()
        except ValueError:
            continue
        current = 0 <= (ends - ran).days <= RESTORE_MAX_AGE_DAYS
        break
    return lines[0], current


def _live_books(state: SqliteState, settings: Any, ends: date) -> list[SoakLine]:
    """The soak summary of each portfolio that trades real money, up to the
    quarter's end (or today, while it runs)."""
    from stonks.production.live import real_money
    from stonks.production.soak import soak_report

    try:
        ids = real_money.real_money_portfolios(state, settings)
    except Exception as exc:
        _log.warning("controls_review.live_books_unread", error=str(exc))
        return []
    end = min(ends, SYSTEM_CLOCK.now().date())
    names: dict[str, str] = {}
    if ids and _table(state, "portfolios"):
        names = {str(r["id"]): str(r["name"]) for r in state.sql("SELECT id, name FROM portfolios")}
    out: list[SoakLine] = []
    for pid in ids:
        name = names.get(pid, pid)
        try:
            report = soak_report(state, portfolio_id=pid, days=SOAK_DAYS, end=end)
        except Exception as exc:
            _log.warning("controls_review.soak_failed", portfolio_id=pid, error=str(exc))
            out.append(SoakLine(pid, name, 0, 0, 0, 0, ["the soak summary could not be read"]))
            continue
        out.append(
            SoakLine(
                portfolio_id=pid,
                name=name,
                days_observed=report.days_observed,
                orders=report.orders,
                rejected=report.rejected,
                unknown=report.unknown,
                findings=list(report.findings),
            )
        )
    return out


def latest_sign_off(state: SqliteState, quarter: str) -> SignOff | None:
    if not reviews_enabled(state):
        return None
    rows = state.sql(
        f"SELECT id, quarter, signed_off_by, signed_off_at, notes FROM {TABLE}"
        " WHERE quarter = ? ORDER BY id DESC LIMIT 1",
        [quarter],
    )
    if not rows:
        return None
    r = rows[0]
    return SignOff(
        id=int(r["id"]),
        quarter=r["quarter"],
        signed_off_by=r["signed_off_by"],
        signed_off_at=r["signed_off_at"],
        notes=r["notes"],
    )


def build_checklist(state: SqliteState, base_settings: Any, quarter: str) -> Checklist:
    """The checklist of ``quarter``: limits as they are now, the quarter's
    trips, the drill, the restore test, the real-money books' soak and any
    sign-off."""
    starts, ends = quarter_bounds(quarter)
    enabled, limits = _limits(state, base_settings)
    last, current = _drill(state, ends)
    restore, restore_current = _restore(base_settings, ends)
    return Checklist(
        quarter=quarter,
        starts=starts,
        ends=ends,
        risk_enabled=enabled,
        limits=limits,
        trips=_trips(state, starts, ends),
        last_drill=last,
        drill_current=current,
        last_restore=restore,
        restore_current=restore_current,
        live_books=_live_books(state, base_settings, ends),
        signed_off=latest_sign_off(state, quarter),
    )


def sign_off(state: SqliteState, checklist: Checklist, *, actor: str, notes: str = "") -> SignOff:
    """Record that ``actor`` reviewed ``checklist``. A quarter may be signed
    off again (a later look); the newest row is the one shown."""
    actor_ = (actor or "").strip()
    if not actor_:
        raise ValueError("a sign-off needs an actor")
    now = datetime.now(UTC).isoformat()
    with state.transaction():
        cur = state.execute(
            f"INSERT INTO {TABLE} (quarter, signed_off_by, signed_off_at, notes, checklist_json)"
            " VALUES (?, ?, ?, ?, ?)",
            [
                checklist.quarter,
                actor_,
                now,
                notes.strip(),
                json.dumps(checklist.as_dict(), default=str),
            ],
        )
    _log.info("controls_review.signed_off", quarter=checklist.quarter, actor=actor_)
    return SignOff(
        id=int(cur.lastrowid or 0),
        quarter=checklist.quarter,
        signed_off_by=actor_,
        signed_off_at=now,
        notes=notes.strip(),
    )


def send_reminder(state: SqliteState, today: date, publish: Any = None) -> bool:
    """Tell every admin the quarter's controls review is due, once per
    quarter (the notification's dedupe key), unless it is signed off.
    Returns whether a reminder went out. Never raises on a failed send."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    quarter = quarter_of(today)
    if latest_sign_off(state, quarter) is not None:
        return False
    event = Event(
        category="system",
        level="warning",
        title=f"Controls review for {quarter}",
        body=(
            "Check every risk limit and its last change, the halts that tripped this quarter, "
            "the newest restore test and the soak of each real-money portfolio, and run the "
            "Stop trading drill (stonks halts drill). Then sign the review off on the Halts "
            "page. Nothing is blocked while it waits."
        ),
        audience=Audience.admins(),
        dedupe_key=f"controls_review:{quarter}",
        deep_link="/ops/halts",
    )
    try:
        (publish or configured_router(state).publish)(event)
    except Exception as exc:
        _log.error("controls_review.remind_failed", quarter=quarter, error=str(exc))
        return False
    return True

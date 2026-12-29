"""The quarterly report per live route (REQ-LEAD-BRK-13).

A route is where a real-money portfolio's orders go: the system broker
(``[brokers].kind``) for the default portfolio, else the provider of the
portfolio's broker connection (``ibkr``, ``etoro``, ...). For each route and
quarter the report counts:

- **orders sent**: ledger orders of a live portfolio, created in the
  quarter while it traded real money, that reached the broker (they carry a
  broker reference or a broker order id). Protective stops count;
- **sent twice** (target 0): orders beyond the first that the same decision
  sent, one decision being a portfolio, tick, strategy, ticker and side.
  Protective stops, slices of a parent order and a replacement of an
  earlier order are their own decisions and never count;
- **unexplained differences** (target 0): the items of every reconcile
  check in the quarter that found drift (``reconcile_reports``, status
  ``drift``);
- **protected positions** (target 100%): of the positions held through
  Stonks today, those a confirmed resting stop covers in full, or all of
  them when the owner accepted in writing to hold them with no stop
  (``production.live.stop_choice``). It reads today, since the ledger
  keeps no past stop coverage.

The report names routes and counts only: no person, portfolio, account,
ticker or amount. It reads the state DB and never writes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.production.controls_review import quarter_bounds
from stonks.production.live.stages import REAL_MONEY, stages_enabled
from stonks.production.live.stops import SettingsFor
from stonks.store.state import SqliteState

__all__ = ["RouteQuarter", "RouteReport", "route_report"]


@dataclass(frozen=True)
class RouteQuarter:
    """One route's quarter."""

    route: str
    #: Live portfolios on this route in the quarter (a count only).
    portfolios: int
    orders_sent: int
    sent_twice: int
    unexplained: int
    #: Positions held through Stonks on this route today.
    positions: int
    #: Of those, covered by a confirmed resting stop or a written acceptance.
    protected: int

    @property
    def protected_share(self) -> float | None:
        """``None`` when nothing is held."""
        return None if self.positions == 0 else round(self.protected / self.positions, 4)

    @property
    def on_target(self) -> bool:
        share = self.protected_share
        return self.sent_twice == 0 and self.unexplained == 0 and share in (None, 1.0)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["protected_share"] = self.protected_share
        data["on_target"] = self.on_target
        return data


@dataclass(frozen=True)
class RouteReport:
    quarter: str
    starts: date
    ends: date
    built_at: datetime
    routes: tuple[RouteQuarter, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "quarter": self.quarter,
            "starts": self.starts.isoformat(),
            "ends": self.ends.isoformat(),
            "built_at": self.built_at.isoformat(),
            "routes": [r.to_dict() for r in self.routes],
        }


#: A portfolio's stretches of real money: (from, until), until ``None`` = still.
Windows = list[tuple[str, str | None]]


def route_report(
    state: SqliteState,
    settings: Any,
    quarter: str,
    *,
    today: date | None = None,
    settings_for: Callable[[str], SettingsFor] | None = None,
) -> RouteReport:
    """The report for ``quarter`` (``YYYY-Qn``). ``settings_for`` gives a
    portfolio's protective stop settings (default: its book's own, as the
    daily run reads them). A bad quarter raises :class:`ValueError`."""
    starts, ends = quarter_bounds(quarter)
    today = today or SYSTEM_CLOCK.now().date()
    lo, hi = starts.isoformat(), date.fromordinal(ends.toordinal() + 1).isoformat()
    windows = _live_windows(state, settings, hi)
    routes: dict[str, list[str]] = {}
    for pid in sorted(windows):
        route = _route_of(state, settings, pid)
        if route is not None and _overlaps(windows[pid], lo, hi):
            routes.setdefault(route, []).append(pid)
    lines = []
    for route in sorted(routes):
        pids = routes[route]
        sent = twice = unexplained = positions = protected = 0
        for pid in pids:
            s, t = _orders(state, pid, windows[pid], lo, hi)
            sent += s
            twice += t
            unexplained += _unexplained(state, pid, starts, ends)
            if _live_on(windows[pid], today.isoformat()):
                held, covered = _protection(state, settings, pid, today, settings_for)
                positions += held
                protected += covered
        lines.append(RouteQuarter(route, len(pids), sent, twice, unexplained, positions, protected))
    return RouteReport(quarter, starts, ends, SYSTEM_CLOCK.now(), tuple(lines))


def _default_is_live(settings: Any) -> bool:
    """The system broker is a live account. Unlike the halts, which read a
    broken broker block as live to be safe, a report reads it as not live."""
    from stonks.execution.brokers import broker_mode

    try:
        return settings.brokers.kind != "simulated" and broker_mode(settings) == "live"
    except Exception:
        return False


def _live_windows(state: SqliteState, settings: Any, until: str) -> dict[str, Windows]:
    """Every portfolio that traded real money before ``until``, with when."""
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID

    out: dict[str, Windows] = {}
    if stages_enabled(state):
        rows = state.sql(
            "SELECT portfolio_id, to_stage, created_at FROM live_stage_changes"
            " WHERE created_at < ? ORDER BY portfolio_id, created_at, id",
            [until],
        )
        opened: dict[str, str] = {}
        for row in rows:
            pid, at = str(row["portfolio_id"]), str(row["created_at"])
            live = row["to_stage"] in REAL_MONEY
            if live and pid not in opened:
                opened[pid] = at
            elif not live and pid in opened:
                out.setdefault(pid, []).append((opened.pop(pid), at))
        for pid, at in opened.items():
            out.setdefault(pid, []).append((at, None))
    if _default_is_live(settings):
        out[DEFAULT_PORTFOLIO_ID] = [("", None)]
    return out


def _overlaps(windows: Windows, lo: str, hi: str) -> bool:
    return any(start < hi and (end is None or end > lo) for start, end in windows)


def _live_on(windows: Windows, day: str) -> bool:
    return any(start[:10] <= day and (end is None or end[:10] > day) for start, end in windows)


def _route_of(state: SqliteState, settings: Any, portfolio_id: str) -> str | None:
    from stonks.accounts.models import DEFAULT_PORTFOLIO_ID

    if portfolio_id == DEFAULT_PORTFOLIO_ID and settings.brokers.kind != "simulated":
        return str(settings.brokers.kind)
    rows = state.sql(
        "SELECT c.provider FROM portfolios p JOIN broker_connections c"
        " ON c.id = p.broker_connection_id WHERE p.id = ?",
        [portfolio_id],
    )
    return str(rows[0]["provider"]) if rows else None


def _orders(
    state: SqliteState, portfolio_id: str, windows: Windows, lo: str, hi: str
) -> tuple[int, int]:
    """(orders sent, orders sent twice) for one portfolio in the quarter."""
    from stonks.production.ledger import ledger_columns

    columns = ledger_columns(state, "orders")
    own = [
        f"{c}" if c in columns else f"NULL AS {c}"
        for c in ("broker_ref", "protective", "parent_client_id", "replaces_client_id")
    ]
    rows = state.sql(
        "SELECT client_id, tick_id, strategy_id, ticker, side, broker_order_id, created_at, "
        + ", ".join(own)
        + " FROM orders WHERE portfolio_id = ? AND created_at >= ? AND created_at < ?",
        [portfolio_id, lo, hi],
    )
    sent = [
        r
        for r in rows
        if (r["broker_ref"] or r["broker_order_id"]) and _in_windows(windows, str(r["created_at"]))
    ]
    seen: dict[tuple[Any, ...], int] = {}
    for r in sent:
        if r["protective"] or r["parent_client_id"] or r["replaces_client_id"] or not r["tick_id"]:
            continue
        key = (r["tick_id"], r["strategy_id"], r["ticker"], r["side"])
        seen[key] = seen.get(key, 0) + 1
    return len(sent), sum(n - 1 for n in seen.values())


def _in_windows(windows: Windows, at: str) -> bool:
    return any(start <= at and (end is None or at < end) for start, end in windows)


def _unexplained(state: SqliteState, portfolio_id: str, starts: date, ends: date) -> int:
    import json

    rows = state.sql(
        "SELECT items_json FROM reconcile_reports WHERE portfolio_id = ? AND status = 'drift'"
        " AND as_of >= ? AND as_of <= ?",
        [portfolio_id, starts.isoformat(), ends.isoformat()],
    )
    total = 0
    for row in rows:
        try:
            items = json.loads(row["items_json"] or "[]")
        except ValueError:
            items = []
        total += max(len(items), 1) if isinstance(items, list) else 1
    return total


def _protection(
    state: SqliteState,
    settings: Any,
    portfolio_id: str,
    today: date,
    settings_for: Callable[[str], SettingsFor] | None,
) -> tuple[int, int]:
    """(positions held through Stonks, of those protected) today."""
    from stonks.production.live.stop_choice import stop_risk_acceptance, stop_settings_for
    from stonks.production.live.unprotected import unprotected_positions
    from stonks.production.ownership import manual_positions, owned_positions

    # The report never opens the lake, which the server may hold: the splits
    # the daily run recorded are the ones it knows.
    held = _count(owned_positions(state, portfolio_id, None, on=today).values()) + _count(
        manual_positions(state, portfolio_id, None, on=today).values()
    )
    if held == 0 or stop_risk_acceptance(state, portfolio_id) is not None:
        return held, held
    lookup = (
        settings_for(portfolio_id)
        if settings_for is not None
        else stop_settings_for(state, settings.production.risk, portfolio_id)
    )
    gaps = unprotected_positions(state, portfolio_id, settings_for=lookup, on=today, actions=None)
    open_gaps = sum(1 for g in gaps if g.holder != "outside")
    return held, max(held - open_gaps, 0)


def _count(quantities: Iterable[float]) -> int:
    return sum(1 for q in quantities if abs(q) > 1e-9)

"""Corporate actions on the production portfolios (real and shadow).

The tick values and sizes on **raw** quotes, so a stored portfolio must be
brought to the share basis those quotes are in before anything decides:
on each ex-date a split multiplies held quantities (and the quantities of
orders still working from earlier ticks), and a cash dividend credits
``quantity x amount x (1 - withholding_rate)``. The per-position rules are
the backtest's (:func:`stonks.backtest.corporate_actions.apply_to_portfolio`),
so research and production account for an event identically.

Exactly once, derived from snapshots
------------------------------------
A portfolio snapshot taken **as of** day ``S`` is in the share basis of
the closes on or before ``S``, i.e. it already reflects every event with
``ex_date <= S`` (a position bought on an ex-date was bought at the
post-event price). A tick as of ``D`` therefore applies exactly the events
with ``S < ex_date <= D`` to the portfolio loaded from ``S`` and persists
the result in its own snapshot as of ``D``. Rerunning ``D`` loads that
snapshot and finds nothing due; a tick that crashes (or is a dry run)
before writing its snapshot persisted nothing, so the next tick derives
the same events again from ``S``. No event with ``ex_date > D`` is ever
applied (no look-ahead), and a portfolio with no dated snapshot (freshly
seeded, or legacy rows without ``as_of``) has nothing due.

The since-window rule above is what pre-ledger state files still use. It
assumes the event row and the ex-date bar are both in the lake when the
ex-date tick runs.

The ledger (TO-05)
------------------
Every other book keeps a ``corporate_action_ledger``: each event is handled
once per book, whenever its row reaches the lake, and only once the
lake holds a bar for its ticker on or after the ex-date (before that the
quote is still in the pre-event basis; the event is deferred and reported).
The ledger rows are written in the transaction that writes the tick's
snapshot, so a crash or a dry run persists nothing and a rerun finds the
events handled. A model book (``production.shadow``) keeps its rows under
:func:`model_ledger_id`, from its first evaluation with the ledger on.

Which shares an event acts on
-----------------------------
- **A late event** (its ex-date is at or before the last snapshot) acts on
  the shares held at the close before the ex-date, so shares bought later,
  at post-event quotes, are left alone. A position closed in between is
  skipped. Several late events of one ticker build on each other: a
  dividend is paid on the shares an earlier late split made.
- **An event since the last snapshot** acts on the shares held when it
  comes up. :class:`PlanRun` applies the plan day by day, and the paper
  sweep runs it up to each day before that day's orders fill, so shares
  bought in a gap before the ex-date get the event and shares bought on or
  after it do not.
- **An event at or before the book's first snapshot** is none of its
  business: a ticker's whole history may reach the lake in one night.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from typing import Any

import pandas as pd

from stonks.backtest.corporate_actions import (
    CorporateActionRecord,
    apply_to_portfolio,
    dividend_cash,
)
from stonks.core.corporate_actions import CorporateAction, CorporateActions, Dividend, Split
from stonks.core.types import Portfolio
from stonks.execution.reconcile import NON_TERMINAL_STATUSES
from stonks.fx.units import price_scales, quote_scale
from stonks.logging import get_logger
from stonks.production.ledger import ledger_columns, ledger_filter
from stonks.store.bars import prices_relation
from stonks.store.corporate_actions import LakeCorporateActions, new_events
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.corporate_actions")


def load_corporate_actions(lake: object, tickers: Iterable[str]) -> CorporateActions:
    """Every known event for ``tickers``, dividends in the major currency
    unit (pounds, not pence), the unit of production prices and cash."""
    unique = sorted(set(tickers))
    if not unique:
        return CorporateActions()
    return _in_major_units(lake, LakeCorporateActions(lake).load(unique))


def _in_major_units(lake: Any, actions: CorporateActions) -> CorporateActions:
    paying = [
        t for t, evs in actions.by_ticker.items() if any(isinstance(e, Dividend) for e in evs)
    ]
    if not paying or not hasattr(lake, "sql"):
        return actions
    scales = price_scales(lake, paying)
    # a dividend that names its own currency is in that one, not the quote's
    named = {
        (r.ticker, pd.Timestamp(r.ex_date).date()): quote_scale(r.currency)
        for r in lake.sql(
            "SELECT ticker, ex_date, currency FROM dividends"
            " WHERE ticker = ANY(?) AND currency IS NOT NULL",
            [paying],
        ).itertuples(index=False)
    }
    return CorporateActions.from_events(
        replace(e, amount=e.amount * named.get((e.ticker, e.ex_date), scales.get(e.ticker, 1.0)))
        if isinstance(e, Dividend)
        else e
        for events in actions.by_ticker.values()
        for e in events
    )


def actions_reader(
    open_lake: Callable[[], AbstractContextManager[Any]],
) -> Callable[[Sequence[str]], CorporateActions | None]:
    """The splits and dividends a reconciliation check applies before it
    compares (REQ-EXEC-REC-13), read through ``open_lake``. ``None`` while
    the lake cannot be read: ownership then counts raw fills."""

    def actions_for(tickers: Sequence[str]) -> CorporateActions | None:
        if not tickers:
            return None
        try:
            with open_lake() as lake:
                return load_corporate_actions(lake, tickers)
        except Exception as exc:
            _log.info("reconcile.no_lake", error=str(exc))
            return None

    return actions_for


def events_due(
    actions: CorporateActions, *, since: date | None, as_of: date
) -> list[CorporateAction]:
    """Events with ``since < ex_date <= as_of``, oldest first (splits
    before dividends on one ex-date); none when ``since`` is ``None``."""
    if since is None or since >= as_of:
        return []
    due = [
        event
        for events in actions.by_ticker.values()
        for event in events
        if since < event.ex_date <= as_of
    ]
    return sorted(due, key=lambda e: (e.ex_date, isinstance(e, Dividend), e.ticker))


def apply_corporate_actions(
    portfolio: Portfolio,
    actions: CorporateActions,
    *,
    since: date | None,
    as_of: date,
    withholding_rate: float = 0.0,
) -> list[CorporateActionRecord]:
    """Apply the events due in ``(since, as_of]`` to ``portfolio`` in place;
    returns one record per event that touched a held position."""
    records: list[CorporateActionRecord] = []
    for event in events_due(actions, since=since, as_of=as_of):
        record = apply_to_portfolio(
            portfolio,
            event,
            datetime.combine(event.ex_date, time()),
            withholding_rate=withholding_rate,
        )
        if record is not None:
            records.append(record)
    return records


def working_orders(state: SqliteState) -> dict[str, str]:
    """``client_id -> ticker`` of ledger orders still working (not filled /
    rejected / cancelled). Captured before a tick places anything, these
    are exactly the orders sized in an earlier tick, in pre-event shares."""
    placeholders = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    rows = state.sql(
        f"SELECT client_id, ticker FROM orders WHERE status IN ({placeholders}) ORDER BY client_id",
        list(NON_TERMINAL_STATUSES),
    )
    return {r["client_id"]: r["ticker"] for r in rows}


def adjust_working_orders(
    state: SqliteState,
    client_ids: Sequence[str],
    actions: CorporateActions,
    *,
    since: date | None,
    as_of: date,
    now: str,
) -> int:
    """Re-express the listed working orders in post-split shares (quantity
    x ratio, limit price / ratio) for every split due in ``(since, as_of]``.
    Call inside the transaction that writes the tick's snapshot, so the
    adjustment persists exactly when the snapshot that marks the splits as
    applied does. Returns the number of order rows updated."""
    splits = [e for e in events_due(actions, since=since, as_of=as_of) if isinstance(e, Split)]
    if not client_ids or not splits:
        return 0
    status_ph = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    ids_ph = ",".join("?" for _ in client_ids)
    touched = 0
    for split in splits:
        _rescale_fills(state, client_ids, split, status_ph)
        stop, stop_arg = _stop_rescale(state, split.ratio)
        cursor = state.execute(
            "UPDATE orders SET quantity = quantity * ?,"
            f" limit_price = limit_price / ?{stop}, updated_at = ?"
            f" WHERE ticker = ? AND status IN ({status_ph}) AND client_id IN ({ids_ph})",
            [
                split.ratio,
                split.ratio,
                *stop_arg,
                now,
                split.ticker,
                *NON_TERMINAL_STATUSES,
                *client_ids,
            ],
        )
        touched += cursor.rowcount
    return touched


def record_as_dict(record: CorporateActionRecord) -> dict[str, object]:
    """JSON-ready form for tick summaries."""
    return {
        "ex_date": record.timestamp.date().isoformat(),
        "ticker": record.ticker,
        "kind": record.kind,
        "value": record.value,
        "quantity_before": record.quantity_before,
        "quantity_after": record.quantity_after,
        "cash_delta": record.cash_delta,
    }


# ---- the per-portfolio ledger (TO-05) --------------------------------------------

#: What a book's ledger holds: ticker and kind, to ex-date and value.
type HandledEvents = Mapping[tuple[str, str], Mapping[date, float]]
#: A book's positions as of one day.
type Snapshot = tuple[date, Mapping[str, float]]

LEDGER = "corporate_action_ledger"
LEDGER_START = "corporate_action_ledger_start"


def ledger_enabled(state: SqliteState) -> bool:
    """Whether the ledger exists (migration 018 applied)."""
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [LEDGER])
    return bool(rows)


def _kind(event: CorporateAction) -> str:
    return "split" if isinstance(event, Split) else "dividend"


def _value(event: CorporateAction) -> float:
    return event.ratio if isinstance(event, Split) else event.amount


def event_as_dict(event: CorporateAction) -> dict[str, object]:
    return {
        "ex_date": event.ex_date.isoformat(),
        "ticker": event.ticker,
        "kind": _kind(event),
        "value": _value(event),
    }


@dataclass(frozen=True)
class PlannedAction:
    event: CorporateAction
    #: Shares held at the close before the ex-date, in the ex-date's basis.
    #: ``None``: whatever is held when the event comes up, as no snapshot
    #: was taken since the ex-date.
    base_quantity: float | None
    #: Ratio of the later splits the book already went through: the shares a
    #: late split adds went through them too.
    carry: float = 1.0


@dataclass
class CorporateActionPlan:
    """What a tick does with the events of one portfolio."""

    #: Due now, by ex-date: applied to the portfolio and recorded in the
    #: ledger.
    due: list[PlannedAction] = field(default_factory=list)
    #: Due by date, but the ex-date bar is not in the lake yet.
    deferred: list[CorporateAction] = field(default_factory=list)

    @property
    def splits(self) -> list[Split]:
        return [p.event for p in self.due if isinstance(p.event, Split)]


def plan_corporate_actions(
    state: SqliteState,
    lake: Any,
    actions: CorporateActions,
    *,
    portfolio_id: str,
    as_of: date,
) -> CorporateActionPlan:
    """:func:`plan_events` for a real portfolio, from its tick snapshots. A
    portfolio newer than the ledger starts at its first one."""
    return plan_events(
        lake,
        actions,
        as_of=as_of,
        start=ledger_start(state, portfolio_id) or _first_snapshot_day(state, portfolio_id),
        handled=handled_events(state, portfolio_id),
        history=lambda: _snapshot_history(state, portfolio_id),
    )


def plan_events(
    lake: Any,
    actions: CorporateActions,
    *,
    as_of: date,
    start: date | None,
    handled: HandledEvents,
    history: Callable[[], Sequence[Snapshot]],
) -> CorporateActionPlan:
    """The events of ``actions`` not yet ``handled`` with ``ex_date <=
    as_of`` (after ``start``, if there is one), split into due (ex-date bar
    present) and deferred. ``history`` gives the book's snapshots, one per
    day, oldest first, and is read only when there is an event to place."""
    plan = CorporateActionPlan()
    candidates = [
        event
        for event in _unhandled(actions, handled)
        if event.ex_date <= as_of and (start is None or event.ex_date > start)
    ]
    if not candidates:
        return plan
    snapshots = list(history())
    candidates.sort(key=lambda e: (e.ex_date, isinstance(e, Dividend), e.ticker))
    last_bar = _last_bar_dates(lake, sorted({e.ticker for e in candidates}), as_of)
    for event in candidates:
        seen = last_bar.get(event.ticker)
        if seen is None or seen < event.ex_date:
            plan.deferred.append(event)
            continue
        if snapshots and event.ex_date > snapshots[-1][0]:
            plan.due.append(PlannedAction(event, None))
            continue
        base = _base_quantity(snapshots, event, actions)
        carry = 1.0
        if isinstance(event, Split) and base != 0:
            done = handled.get((event.ticker, "split"), {})
            later = [
                e
                for e in actions.for_ticker(event.ticker)
                if isinstance(e, Split) and e.ex_date > event.ex_date and e.ex_date in done
            ]
            carry = math.prod(e.ratio for e in later)
            snapshots = _with_late_split(snapshots, event, base, later)
        plan.due.append(PlannedAction(event, base, carry))
    return plan


def _unhandled(actions: CorporateActions, handled: HandledEvents) -> list[CorporateAction]:
    """The events the ledger has no row for. One it holds under the date
    another vendor gave it counts as handled."""
    out: list[CorporateAction] = []
    for ticker, events in actions.by_ticker.items():
        for kind in ("split", "dividend"):
            out += new_events(
                [e for e in events if _kind(e) == kind],
                handled.get((ticker, kind), {}),
                day=lambda e: e.ex_date,
                value=_value,
            )
    return out


def _with_late_split(
    snapshots: Sequence[Snapshot], split: Split, base: float, later: Sequence[Split]
) -> list[Snapshot]:
    """``snapshots`` as they would read had ``split`` been known on its
    ex-date, so the next late event counts the shares it made."""
    out: list[Snapshot] = []
    for day, positions in snapshots:
        held = float(positions.get(split.ticker, 0.0))
        if day >= split.ex_date and held != 0:
            carry = math.prod(e.ratio for e in later if e.ex_date <= day)
            positions = {**positions, split.ticker: _split_shares(held, split, base, carry)}
        out.append((day, positions))
    return out


def _split_shares(held: float, split: Split, base: float, carry: float) -> float:
    """``held`` plus the shares ``split`` makes of ``base``, never crossing
    zero."""
    after = held + (split.ratio - 1.0) * base * carry
    return max(after, 0.0) if base > 0 else min(after, 0.0)


class PlanRun:
    """Applies a plan's due events to ``portfolio`` in place, oldest first
    and each once: :meth:`through` up to a day, :meth:`finish` the rest.

    A split adds ``(ratio - 1) x base`` shares (never crossing zero); a
    dividend credits ``base x amount x (1 - withholding_rate)``. The base is
    signed: a short grows short on a split and pays the dividend in full
    (roadmap 16.1). ``records`` holds one record per event that changed the
    portfolio."""

    def __init__(
        self, portfolio: Portfolio, plan: CorporateActionPlan, *, withholding_rate: float = 0.0
    ) -> None:
        self._portfolio = portfolio
        self._left = list(plan.due)
        self._withholding_rate = withholding_rate
        self.records: list[CorporateActionRecord] = []

    def through(self, day: date) -> None:
        """Apply the events with ``ex_date <= day`` not applied yet."""
        while self._left and self._left[0].event.ex_date <= day:
            self._apply(self._left.pop(0))

    def finish(self) -> list[CorporateActionRecord]:
        self.through(date.max)
        return self.records

    def _apply(self, planned: PlannedAction) -> None:
        event = planned.event
        positions = self._portfolio.positions
        held = positions.get(event.ticker, 0.0)
        base = held if planned.base_quantity is None else planned.base_quantity
        if base == 0:
            return
        stamp = datetime.combine(event.ex_date, time())
        if isinstance(event, Split):
            after = _split_shares(held, event, base, planned.carry)
            if after != 0:
                positions[event.ticker] = after
            else:
                positions.pop(event.ticker, None)
            record = CorporateActionRecord(
                stamp, event.ticker, "split", event.ratio, held, after, 0.0
            )
        else:
            cash = dividend_cash(base, event.amount, self._withholding_rate)
            self._portfolio.cash += cash
            record = CorporateActionRecord(
                stamp, event.ticker, "dividend", event.amount, held, held, cash
            )
        self.records.append(record)


def record_plan(
    state: SqliteState,
    plan: CorporateActionPlan,
    records: Sequence[CorporateActionRecord],
    *,
    portfolio_id: str,
    tick_id: str,
    now: str,
) -> None:
    """Write one ledger row per due event (call inside the snapshot's
    transaction)."""
    by_key = {(r.ticker, r.timestamp.date(), r.kind): r for r in records}
    for planned in plan.due:
        event = planned.event
        rec = by_key.get((event.ticker, event.ex_date, _kind(event)))
        state.execute(
            f"INSERT OR IGNORE INTO {LEDGER} (portfolio_id, ticker, ex_date, kind, value,"
            " quantity_before, quantity_after, cash_delta, tick_id, applied_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                portfolio_id,
                event.ticker,
                event.ex_date.isoformat(),
                _kind(event),
                _value(event),
                rec.quantity_before if rec else 0.0,
                rec.quantity_after if rec else 0.0,
                rec.cash_delta if rec else 0.0,
                tick_id,
                now,
            ],
        )


def adjust_orders_for_splits(
    state: SqliteState, client_ids: Sequence[str], splits: Sequence[Split], *, now: str
) -> int:
    """Re-express working orders decided before each split's ex-date in
    post-split shares (:func:`_decision_days`)."""
    if not client_ids or not splits:
        return 0
    decided = _decision_days(state, client_ids)
    status_ph = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    touched = 0
    for split in splits:
        earlier = [c for c in client_ids if decided.get(c, date.min) < split.ex_date]
        if not earlier:
            continue
        ids_ph = ",".join("?" for _ in earlier)
        _rescale_fills(state, earlier, split, status_ph)
        stop, stop_arg = _stop_rescale(state, split.ratio)
        cursor = state.execute(
            "UPDATE orders SET quantity = quantity * ?,"
            f" limit_price = limit_price / ?{stop}, updated_at = ?"
            f" WHERE ticker = ? AND status IN ({status_ph}) AND client_id IN ({ids_ph})",
            [
                split.ratio,
                split.ratio,
                *stop_arg,
                now,
                split.ticker,
                *NON_TERMINAL_STATUSES,
                *earlier,
            ],
        )
        touched += cursor.rowcount
    return touched


def _stop_rescale(state: SqliteState, ratio: float) -> tuple[str, list[float]]:
    """The ``stop_price`` part of a split's order update (migration 028): a
    working stop (a protective stop, roadmap 19.10) moves with the shares.
    So does the arrival quote its fills are judged against (migration 144)."""
    known = {r["name"] for r in state.sql("SELECT name FROM pragma_table_info('orders')")}
    moved = [c for c in ("stop_price", "arrival_bid", "arrival_ask") if c in known]
    return "".join(f", {c} = {c} / ?" for c in moved), [ratio] * len(moved)


def _rescale_fills(
    state: SqliteState, client_ids: Sequence[str], split: Split, status_ph: str
) -> None:
    """Move the fills already booked for the working orders to post-split
    shares (quantity x ratio, prices / ratio, notional unchanged). The
    broker reports its cumulative fill in post-split shares, so without
    this the next reconcile would book the difference as a new fill."""
    ids_ph = ",".join("?" for _ in client_ids)
    arrival = ", arrival_price = arrival_price / ?" if _has_arrival(state) else ""
    state.execute(
        f"UPDATE fills SET quantity = quantity * ?, price = price / ?{arrival}"
        f" WHERE ticker = ? AND order_client_id IN ({ids_ph}) AND order_client_id IN"
        f" (SELECT client_id FROM orders WHERE status IN ({status_ph}))",
        [
            split.ratio,
            split.ratio,
            *([split.ratio] if arrival else []),
            split.ticker,
            *client_ids,
            *NON_TERMINAL_STATUSES,
        ],
    )


def _has_arrival(state: SqliteState) -> bool:
    cols = {r["name"] for r in state.sql("SELECT name FROM pragma_table_info('fills')")}
    return "arrival_price" in cols


def _decision_days(state: SqliteState, client_ids: Sequence[str]) -> dict[str, date]:
    """The day whose prices each order was sized on. A strategy's order
    leads its client id with it (``make_client_id``). A protective stop's id
    leads with its entry's day, and a manual order's with none, so both go
    by when they were decided. An order with neither is left out."""
    cols = ledger_columns(state, "orders")
    stop = "COALESCE(protective, 0)" if "protective" in cols else "0"
    decided = "COALESCE(decided_at, created_at)" if "decided_at" in cols else "created_at"
    marks = ",".join("?" for _ in client_ids)
    out: dict[str, date] = {}
    for r in state.sql(
        f"SELECT client_id, {stop} AS stop, {decided} AS decided FROM orders"
        f" WHERE client_id IN ({marks})",
        list(client_ids),
    ):
        own = None if r["stop"] else _leading_day(r["client_id"])
        day = own or _leading_day(r["decided"])
        if day is not None:
            out[r["client_id"]] = day
    return out


def _leading_day(text: str | None) -> date | None:
    try:
        return date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


#: Prefix of a model book's id in the ledger (no portfolio id has a colon).
_MODEL_LEDGER = "model:"


def model_ledger_id(book_id: str) -> str:
    """The id a model book's ledger rows are kept under."""
    return f"{_MODEL_LEDGER}{book_id}"


def start_ledger(state: SqliteState, portfolio_id: str, start: date) -> None:
    """Have the ledger of ``portfolio_id`` begin after ``start``, unless it
    has begun: what happened up to then was handled by the old rule."""
    state.execute(
        f"INSERT OR IGNORE INTO {LEDGER_START} (portfolio_id, start_as_of) VALUES (?, ?)",
        [portfolio_id, start.isoformat()],
    )


def ledger_start(state: SqliteState, portfolio_id: str) -> date | None:
    rows = state.sql(
        f"SELECT start_as_of FROM {LEDGER_START} WHERE portfolio_id = ?", [portfolio_id]
    )
    return date.fromisoformat(rows[0]["start_as_of"]) if rows else None


def handled_events(state: SqliteState, portfolio_id: str) -> HandledEvents:
    rows = state.sql(
        f"SELECT ticker, ex_date, kind, value FROM {LEDGER} WHERE portfolio_id = ?",
        [portfolio_id],
    )
    out: dict[tuple[str, str], dict[date, float]] = {}
    for r in rows:
        out.setdefault((r["ticker"], r["kind"]), {})[date.fromisoformat(r["ex_date"])] = r["value"]
    return out


def _last_bar_dates(lake: Any, tickers: Sequence[str], as_of: date) -> dict[str, date]:
    """Each ticker's latest daily bar date on or before ``as_of``."""
    if not tickers or not hasattr(lake, "sql"):
        return {}
    df = lake.sql(
        f"SELECT ticker, MAX(date) AS latest FROM {prices_relation(lake, tickers)}"
        " WHERE ticker = ANY(?) AND date <= ? GROUP BY ticker",
        [list(tickers), as_of],
    )
    out: dict[str, date] = {}
    for row in df.itertuples(index=False):
        latest = row.latest
        out[row.ticker] = latest.date() if isinstance(latest, datetime) else latest
    return out


def _first_snapshot_day(state: SqliteState, portfolio_id: str) -> date | None:
    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id, tick_only=True)
    [row] = state.sql(f"SELECT MIN(as_of) AS first FROM portfolio_snapshots WHERE {where}", params)
    return date.fromisoformat(row["first"]) if row["first"] else None


def _snapshot_history(state: SqliteState, portfolio_id: str) -> list[Snapshot]:
    """The portfolio's tick snapshots, one per day (a rerun's later one
    wins), oldest first."""
    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id, tick_only=True)
    rows = state.sql(
        f"SELECT as_of, positions_json FROM portfolio_snapshots WHERE {where}"
        " AND as_of IS NOT NULL ORDER BY as_of, id",
        params,
    )
    by_day: dict[date, Mapping[str, float]] = {}
    for r in rows:
        by_day[date.fromisoformat(r["as_of"])] = json.loads(r["positions_json"])
    return sorted(by_day.items())


def _base_quantity(
    history: Sequence[Snapshot],
    event: CorporateAction,
    actions: CorporateActions,
) -> float:
    """Shares of ``event.ticker`` held at the close before its ex-date, in
    the ex-date's basis: the latest snapshot dated before the ex-date,
    scaled by the splits in between. Zero when there is none, or when the
    position was closed at any snapshot since (bought back later means
    bought at post-event quotes). Signed: a short's base is negative, and
    a flip from short to long (or back) in between counts as closed."""
    before = [(day, pos) for day, pos in history if day < event.ex_date]
    if not before:
        return 0.0
    day0, positions0 = before[-1]
    quantity = float(positions0.get(event.ticker, 0.0))
    if quantity == 0:
        return 0.0
    for day, positions in history:
        if day > day0 and float(positions.get(event.ticker, 0.0)) * quantity <= 0:
            return 0.0
    for other in actions.by_ticker.get(event.ticker, ()):
        if not isinstance(other, Split) or other is event:
            continue
        if day0 < other.ex_date < event.ex_date or (
            isinstance(event, Dividend) and other.ex_date == event.ex_date
        ):
            quantity *= other.ratio
    return quantity

"""What feeds the split of the gap between a real result and its replayed
test (REQ-LEAD-GAP-10, P22): one :class:`~stonks.insights.return_gap.SessionGap`
per session of a real-money portfolio, built from its own ledger and the
replay's fills.

The replay starts from the portfolio's value on its first live day and then
runs on its own, so its money is scaled to the real book: by the first day's
value, and again by each deposit or withdrawal. Until a deposit is invested
the real book holds less of each name than the scaled replay, a difference a
person made.

Per session, from the ledger:

- **what was decided** on the session before: the order tickets, with the
  shares sent and what came back (``order_tickets``, ``fills``, the slices
  of an execution algo counted with their parent);
- **why fewer shares went out**: a ticket a person rejected or let lapse, a
  halt, a refused order, or the step that kept the ticker out
  (``trade_decisions``). Less than one share is rounding. With none of
  these, a change a person made to the portfolio since its first day
  (:mod:`.record_events`), else no reason, which stays unexplained;
- **other fills**: orders by hand, and orders a rule made (a stop).

The replay is rerun from the first live day after every session. A past
session it now scores differently was moved by data that was revised since,
and that move is its own part.

The splits are stored per session (``live_gap_days``) and written again on
each run, because a rerun may move them. Nothing here places, holds or
changes an order.
"""

from __future__ import annotations

import json
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.core.types import Portfolio as Book
from stonks.insights.flows import external_flows
from stonks.insights.return_gap import (
    PARTS,
    Part,
    RealOrder,
    Reason,
    ReplayOrder,
    SessionGap,
    SessionSplit,
    split_sessions,
)
from stonks.insights.returns import Flow
from stonks.logging import get_logger
from stonks.production.live.record import BacktestReplay, RecordDay, ReplayRun
from stonks.production.live.settings import ReturnGapAlertSettings
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.gap_sessions")

TABLE = "live_gap_days"
NO_RUN = "the portfolio never moved up to real money"

#: Steps of a decision that trimmed or refused an order, and the reason
#: each one is for the split.
_STEP_REASONS: dict[str, Reason] = {
    "halt": "halted",
    "lots": "rounded",
    "universe": "blocked",
    "buffer": "blocked",
    "stale_price": "blocked",
    "risk_rule": "blocked",
    "scope": "blocked",
    "external": "blocked",
}
#: Events of a record that mean a person changed what it trades.
_CHANGES = frozenset({"strategy", "model_version", "weight", "limit", "amount", "stage"})


class GapMarket(Protocol):
    """Prices and rates the split needs, in the portfolio's currency terms."""

    def closes(
        self, tickers: Sequence[str], start: date, end: date
    ) -> Mapping[str, Mapping[date, float]]:
        """Raw daily closes in the lake's own unit."""
        ...

    def unit(self, ticker: str, day: date) -> float:
        """The portfolio's currency per one unit of the lake's price."""
        ...

    def rate(self, ticker: str, day: date) -> float:
        """The portfolio's currency per one unit of the ticker's major
        currency, the unit the ledger keeps prices in."""
        ...

    def actions(
        self, tickers: Sequence[str], start: date, end: date
    ) -> Iterable[tuple[str, date, str, float]]:
        """``(ticker, ex-date, "split" or "dividend", value)``."""
        ...


@dataclass
class _Window:
    """One session of the real book: after ``before``, through ``day``."""

    before: date
    day: date
    value_before: float
    value: float
    flow: float = 0.0
    real: list[RealOrder] = field(default_factory=list[RealOrder])


def _values(state: SqliteState, portfolio_id: str, since: date) -> list[tuple[date, float]]:
    rows = state.sql(
        "SELECT as_of, total_value FROM portfolio_snapshots s WHERE portfolio_id = ?"
        " AND as_of >= ? AND id = (SELECT MAX(id) FROM portfolio_snapshots"
        " WHERE portfolio_id = s.portfolio_id AND as_of = s.as_of) ORDER BY as_of",
        [portfolio_id, since.isoformat()],
    )
    return [(date.fromisoformat(r["as_of"][:10]), float(r["total_value"])) for r in rows]


def _windows(
    values: Sequence[tuple[date, float]], replayed: set[date], flows: Sequence[Flow]
) -> list[_Window]:
    """The sessions both books have a value for. A day the real book
    missed joins the next one."""
    both = [(d, v) for d, v in values if d in replayed]
    out: list[_Window] = []
    for (before, v0), (day, v1) in zip(both, both[1:], strict=False):
        flow = sum(f.amount for f in flows if before < f.day <= day)
        out.append(_Window(before, day, v0, v1, flow))
    return out


def build_sessions(
    state: SqliteState,
    portfolio_id: str,
    run: ReplayRun,
    start: Book,
    market: GapMarket,
    *,
    first_day: date,
    stored: Sequence[RecordDay] = (),
    fx_loader: Any = None,
) -> list[SessionGap]:
    """Every session of the record as the split reads it. Empty while the
    replay or the real book has fewer than two values in common."""
    curve = {_day(d): float(v) for d, v in zip(run.dates, run.curve, strict=False)}
    flows = external_flows(state, portfolio_id, fx_loader=fx_loader)
    windows = _windows(_values(state, portfolio_id, first_day), set(curve), flows)
    if not windows or curve[windows[0].before] <= 0:
        return []
    last = windows[-1].day
    fills_by_day: dict[date, list[Any]] = defaultdict(list)
    for f in run.fills:
        fills_by_day[f.filled_at.date()].append(f)
    ledger = _Ledger(state, portfolio_id, windows, first_day)
    tickers = sorted({*start.positions, *(f.ticker for f in run.fills), *ledger.tickers})
    closes = {
        t: sorted(by_day.items())
        for t, by_day in market.closes(tickers, windows[0].before, last).items()
    }
    actions = list(market.actions(tickers, windows[0].before, last))
    replay_ticker = next((f.ticker for f in run.fills), next(iter(start.positions), None))

    def unit(day: date) -> float:
        return market.unit(replay_ticker, day) if replay_ticker else 1.0

    was = {d.session_date: d.replay_return for d in stored}
    now = _returns(run)
    held = {t: float(q) for t, q in start.positions.items()}  # the replay's, unscaled
    real_held = dict(held)
    opening = windows[0]
    scale = opening.value_before / (curve[opening.before] * unit(opening.before))
    out: list[SessionGap] = []
    for w in windows:
        base = w.value_before + w.flow
        grown = scale * base / w.value_before if w.value_before > 0 and base > 0 else scale
        rescaled = {t: -(grown - scale) * q for t, q in held.items() if q and grown != scale}
        scale = grown
        splits = {t: v for t, d, kind, v in actions if kind == "split" and w.before < d <= w.day}
        paid = {t: v * market.unit(t, w.day) for t, d, kind, v in actions
                if kind == "dividend" and w.before < d <= w.day}  # fmt: skip
        replay_orders: list[ReplayOrder] = []
        filled = [f for d in sorted(fills_by_day) if w.before < d <= w.day for f in fills_by_day[d]]
        for t, ratio in splits.items():
            if t in held:
                held[t] *= ratio
            if t in real_held:
                real_held[t] *= ratio
        for f in filled:
            u = market.unit(f.ticker, w.day)
            replay_orders.append(
                ReplayOrder(f.ticker, f.side, f.quantity * scale, f.price * u, f.fee * scale * u)
            )
            held[f.ticker] = held.get(f.ticker, 0.0) + f.signed_quantity
        previous = _at(closes, w.before, market)
        after = _at(closes, w.day, market)
        unmoved = _at(closes, w.before, market, rates_of=w.day)
        real_orders = ledger.orders(w, replay_orders, market)
        # what exchange rates did to the real book's holdings (its cash is its own currency)
        currency = sum(
            q / splits.get(t, 1.0) * (unmoved[t] - previous[t])
            for t, q in real_held.items()
            if t in previous
        )
        for o in real_orders:
            sign = 1.0 if o.side == "buy" else -1.0
            real_held[o.ticker] = real_held.get(o.ticker, 0.0) + sign * o.filled
        u = unit(w.day)
        replay_value = curve[w.before]
        moved = 0.0
        if was.get(w.day) is not None and w.day in now:
            moved = scale * replay_value * u * (float(was[w.day] or 0.0) - now[w.day])
        out.append(
            SessionGap(
                day=w.day,
                value=base,
                real_pnl=w.value - base,
                replay_pnl=scale * (curve[w.day] - replay_value) * u,
                replay_orders=tuple(replay_orders),
                real_orders=tuple(real_orders),
                previous_closes=unmoved,
                closes=after,
                revised_data=moved,
                currency=currency,
                rescaled=rescaled,
                splits=splits,
                dividends=paid,
            )
        )
    return out


def _day(d: date | datetime) -> date:
    return d.date() if isinstance(d, datetime) else d


def _returns(run: ReplayRun) -> dict[date, float]:
    from stonks.production.live.record import session_returns

    return session_returns(run.dates, run.curve)


def _at(
    closes: Mapping[str, Sequence[tuple[date, float]]],
    day: date,
    market: GapMarket,
    *,
    rates_of: date | None = None,
) -> dict[str, float]:
    """The last close on or before ``day`` in the portfolio's currency, at
    the rate of ``rates_of`` (default ``day``)."""
    out: dict[str, float] = {}
    for ticker, rows in closes.items():
        i = bisect_right(rows, day, key=lambda r: r[0])
        if i:
            out[ticker] = rows[i - 1][1] * market.unit(ticker, rates_of or day)
    return out


class _Ledger:
    """The real book's orders per session, each with its reason."""

    def __init__(
        self, state: SqliteState, portfolio_id: str, windows: Sequence[_Window], first_day: date
    ) -> None:
        self._state = state
        self._pid = portfolio_id
        start, end = windows[0].before.isoformat(), windows[-1].day.isoformat()
        self._tickets = state.sql(
            "SELECT client_id, as_of, ticker, side, quantity, status, decided_by, decided_at"
            " FROM order_tickets WHERE portfolio_id = ? AND as_of >= ? AND as_of < ?"
            " ORDER BY created_at, id",
            [portfolio_id, start, end],
        )
        self._fills = state.sql(
            "SELECT f.ticker, f.quantity, f.price, f.fee, f.fee_fx_rate,"
            " substr(f.filled_at, 1, 10) AS day, o.client_id, o.parent_client_id, o.side,"
            " o.origin, o.protective, o.decision_context_json"
            " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
            " WHERE f.portfolio_id = ? AND substr(f.filled_at, 1, 10) > ?"
            " AND substr(f.filled_at, 1, 10) <= ? ORDER BY f.id",
            [portfolio_id, start, end],
        )
        #: ``(day, step)`` per ticker, oldest first.
        self._decisions: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for r in state.sql(
            "SELECT as_of, ticker, step FROM trade_decisions WHERE portfolio_id = ?"
            " AND as_of >= ? AND as_of < ? AND outcome IN ('trimmed', 'kept_out')"
            " ORDER BY as_of",
            [portfolio_id, start, end],
        ):
            self._decisions[r["ticker"]].append((r["as_of"][:10], r["step"]))
        self._changed = _first_change(state, portfolio_id, first_day)
        self._halts = _halt_spans(state, portfolio_id)
        self.tickers = {r["ticker"] for r in self._tickets} | {r["ticker"] for r in self._fills}

    def orders(
        self, w: _Window, replay: Sequence[ReplayOrder], market: GapMarket
    ) -> list[RealOrder]:
        lo, hi = w.before.isoformat(), w.day.isoformat()
        tickets = {r["client_id"]: r for r in self._tickets if lo <= r["as_of"][:10] < hi}
        by_ticket: dict[str, list[Any]] = defaultdict(list)
        alone: dict[str, list[Any]] = defaultdict(list)
        for f in self._fills:
            if not lo < f["day"] <= hi:
                continue
            owner = next((c for c in (f["client_id"], f["parent_client_id"]) if c in tickets), None)
            if owner is not None:
                by_ticket[owner].append(f)
            else:
                alone[f["client_id"]].append(f)
        wanted: dict[tuple[str, str], float] = defaultdict(float)
        for r in replay:
            wanted[(r.ticker, r.side)] += r.quantity
        sent: dict[tuple[str, str], float] = defaultdict(float)
        for t in tickets.values():
            sent[(t["ticker"], t["side"])] += float(t["quantity"])
        out: list[RealOrder] = []
        for client_id, t in tickets.items():
            key = (t["ticker"], t["side"])
            short = sent[key] - wanted.get(key, 0.0)
            quantity, reason = self._ticket_reason(t, w, short)
            rate = market.rate(t["ticker"], w.day)
            out.append(_order(t["ticker"], t["side"], quantity, by_ticket[client_id], rate, reason))
        for fills in alone.values():
            f = fills[0]
            quantity = sum(float(x["quantity"]) for x in fills)
            order = _order(
                f["ticker"],
                f["side"],
                quantity,
                fills,
                market.rate(f["ticker"], w.day),
                "blocked" if _by_rule(f) else self._no_reason(w),
                manual=f["origin"] == "manual",
            )
            out.append(order)
        # a replay order no ticket was written for
        for (ticker, side), quantity in wanted.items():
            if (ticker, side) in sent or not quantity:
                continue
            reason = self._why(ticker, side, w, short=-quantity)
            out.append(RealOrder(ticker, side, 0.0, 0.0, 0.0, reason=reason))  # type: ignore[arg-type]
        return out

    def _ticket_reason(self, t: Any, w: _Window, short: float) -> tuple[float, Reason]:
        """The shares that went out for a ticket, and why they differ from
        the replay's."""
        quantity, status = float(t["quantity"]), t["status"]
        if status in ("rejected", "cancelled") or (status == "expired" and not t["decided_at"]):
            return 0.0, "halted"  # a person said no, or nobody said yes
        if status == "failed":
            return 0.0, "blocked"
        return quantity, self._why(t["ticker"], t["side"], w, short=short)

    def _why(self, ticker: str, side: str, w: _Window, *, short: float) -> Reason:
        """Why the shares sent differ from the replay's by ``short``."""
        since, until = w.before.isoformat(), w.day.isoformat()
        for as_of, step in self._decisions.get(ticker, ()):
            reason = _STEP_REASONS.get(step)
            if reason is not None and since <= as_of < until:
                return reason
        if side == "buy" and short < 0 and self._halted(w):
            return "halted"
        if abs(short) < 1.0:
            return "rounded"
        return self._no_reason(w)

    def _no_reason(self, w: _Window) -> Reason:
        return "changed" if self._changed is not None and self._changed <= w.before else "sent"

    def _halted(self, w: _Window) -> bool:
        lo, hi = w.before.isoformat(), w.day.isoformat()
        return any(start <= hi and (end is None or end > lo) for start, end in self._halts)


def _order(
    ticker: str,
    side: Any,
    quantity: float,
    fills: Sequence[Any],
    rate: float,
    reason: Reason,
    *,
    manual: bool = False,
) -> RealOrder:
    filled = sum(float(f["quantity"]) for f in fills)
    paid = sum(float(f["quantity"]) * float(f["price"]) for f in fills)
    fees = sum(float(f["fee"] or 0.0) * float(f["fee_fx_rate"] or 1.0) for f in fills)
    return RealOrder(
        ticker=ticker,
        side=side,
        quantity=max(quantity, filled),
        filled=filled,
        price=paid / filled * rate if filled else 0.0,
        commission=fees,
        reason=reason,
        manual=manual,
    )


def _by_rule(fill: Any) -> bool:
    """A stop or another order a risk rule made."""
    if fill["protective"]:
        return True
    try:
        trigger = json.loads(fill["decision_context_json"] or "{}").get("trigger")
    except (TypeError, ValueError, AttributeError):
        return False
    return trigger in ("risk_rule", "stop")


def _first_change(state: SqliteState, portfolio_id: str, first_day: date) -> date | None:
    """The first day after the record began that a person changed what the
    portfolio trades."""
    from stonks.production.live.record_events import record_events

    days = [
        e.day
        for e in record_events(state, portfolio_id, since=first_day)
        if e.kind in _CHANGES and e.day > first_day
    ]
    return min(days) if days else None


def _halt_spans(state: SqliteState, portfolio_id: str) -> list[tuple[str, str | None]]:
    rows = state.sql(
        "SELECT tripped_at, expires_on, cleared_at FROM risk_halts WHERE scope = 'global'"
        " OR (scope = 'portfolio' AND portfolio_id = ?)"
        " OR (scope = 'user' AND user_id = (SELECT owner_id FROM portfolios WHERE id = ?))",
        [portfolio_id, portfolio_id],
    )
    out: list[tuple[str, str | None]] = []
    for r in rows:
        ends = [str(x)[:10] for x in (r["cleared_at"], r["expires_on"]) if x]
        out.append((str(r["tripped_at"])[:10], min(ends) if ends else None))
    return out


# ---- the lake -------------------------------------------------------------------------


class LakeGapMarket:
    """:class:`GapMarket` from the lake: raw closes, corporate actions and
    the stored exchange rates. A ticker with no stored currency, or a day
    with no rate, counts as the portfolio's own currency."""

    def __init__(self, lake: Any, base_currency: str) -> None:
        self._lake = lake
        self._base = base_currency
        self._fx: Any = None
        self._currencies: dict[str, str | None] = {}

    def closes(
        self, tickers: Sequence[str], start: date, end: date
    ) -> dict[str, dict[date, float]]:
        from datetime import timedelta

        from stonks.store.bars import prices_relation

        out: dict[str, dict[date, float]] = {}
        if not tickers:
            return out
        df = self._lake.sql(
            f"SELECT ticker, date, close FROM {prices_relation(self._lake, tickers)}"
            " WHERE ticker = ANY(?) AND date >= ? AND date <= ?",
            [list(tickers), start - timedelta(days=10), end],
        )
        for ticker, raw, close in zip(df["ticker"], df["date"], df["close"], strict=True):
            if close and close > 0:
                day = raw.date() if isinstance(raw, datetime) else raw
                out.setdefault(str(ticker), {})[day] = float(close)
        return out

    def actions(
        self, tickers: Sequence[str], start: date, end: date
    ) -> list[tuple[str, date, str, float]]:
        df = self._lake.get_corporate_actions(list(tickers))
        return [
            (str(r["ticker"]), r["ex_date"], str(r["kind"]), float(r["value"]))
            for r in df.to_dict("records")
            if start < r["ex_date"] <= end and r["value"]
        ]

    def unit(self, ticker: str, day: date) -> float:
        from stonks.fx.units import quote_scale

        return quote_scale(self._currency(ticker)) * self.rate(ticker, day)

    def rate(self, ticker: str, day: date) -> float:
        from stonks.fx import load_fx_rates
        from stonks.fx.rates import normalize_currency

        code = self._currency(ticker)
        if code is None:
            return 1.0
        major = normalize_currency(code)[0]
        if major == normalize_currency(self._base)[0]:
            return 1.0
        if self._fx is None:
            self._fx = {}
        if major not in self._fx:
            self._fx[major] = load_fx_rates(self._lake, [major, self._base])
        return float(self._fx[major].rate(major, self._base, day) or 1.0)

    def _currency(self, ticker: str) -> str | None:
        if ticker not in self._currencies:
            df = self._lake.sql("SELECT currency FROM instruments WHERE id = ?", [ticker])
            value = df["currency"].iloc[0] if len(df) else None
            self._currencies[ticker] = value if isinstance(value, str) and value.strip() else None
        return self._currencies[ticker]


# ---- the store ------------------------------------------------------------------------


def store_gap_days(
    state: SqliteState,
    portfolio_id: str,
    splits: Sequence[SessionSplit],
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    now = iso_now(clock)
    with state.transaction():
        for s in splits:
            state.execute(
                f"INSERT INTO {TABLE} (portfolio_id, session_date, value, gap, parts_json,"
                " computed_at) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (portfolio_id, session_date) DO UPDATE SET value = excluded.value,"
                " gap = excluded.gap, parts_json = excluded.parts_json,"
                " computed_at = excluded.computed_at",
                [portfolio_id, s.day.isoformat(), s.value, s.gap, json.dumps(s.parts), now],
            )


def gap_days(state: SqliteState, portfolio_id: str) -> list[SessionSplit]:
    """The stored splits, oldest first."""
    rows = state.sql(
        f"SELECT session_date, value, gap, parts_json FROM {TABLE} WHERE portfolio_id = ?"
        " ORDER BY session_date",
        [portfolio_id],
    )
    out: list[SessionSplit] = []
    for r in rows:
        raw = json.loads(r["parts_json"])
        parts: dict[Part, float] = {p: float(raw.get(p, 0.0)) for p in PARTS}
        out.append(
            SessionSplit(
                day=date.fromisoformat(r["session_date"]),
                value=float(r["value"]),
                gap=float(r["gap"]),
                parts=parts,
            )
        )
    return out


def split_record(
    state: SqliteState,
    portfolio_id: str,
    run: ReplayRun,
    market: GapMarket,
    *,
    first_day: date,
    fx_loader: Any = None,
    clock: Clock = SYSTEM_CLOCK,
) -> list[SessionSplit]:
    """Split every session of the portfolio's record by cause, store it and
    return it."""
    from stonks.production.live.record import record_series, start_book

    start = start_book(state, portfolio_id, first_day)
    if start is None:
        return []
    sessions = build_sessions(
        state,
        portfolio_id,
        run,
        start,
        market,
        first_day=first_day,
        stored=record_series(state, portfolio_id),
        fx_loader=fx_loader,
    )
    splits = split_sessions(sessions)
    store_gap_days(state, portfolio_id, splits, clock=clock)
    return splits


def lake_cash_rate(lake: Any) -> Callable[[SqliteState, str, Book, date], float]:
    """The lake's price unit per one unit of a portfolio's currency, from
    the holdings it starts with (:class:`.record.BacktestReplay`)."""

    def rate(state: SqliteState, portfolio_id: str, book: Book, day: date) -> float:
        market = LakeGapMarket(lake, _base_currency(state, portfolio_id))
        unit = market.unit(min(book.positions), day)
        return 1.0 / unit if unit > 0 else 1.0

    return rate


def _base_currency(state: SqliteState, portfolio_id: str) -> str:
    rows = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
    return str(rows[0]["base_currency"]) if rows else "USD"


def split_gaps(
    state: SqliteState,
    lake: Any,
    replay: BacktestReplay,
    portfolio_ids: Sequence[str],
    day: date,
    *,
    alert: ReturnGapAlertSettings,
    publish: Any = None,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Split the record of each portfolio after its session is stored, and
    tell its owner when too much stays unexplained (REQ-LEAD-GAP-11). One
    that fails is logged and the others go on."""
    from contextlib import nullcontext

    from stonks.insights.flows import lake_fx_loader
    from stonks.production.live.record import first_live_day
    from stonks.production.live.return_gap_alert import alert_return_gap

    for portfolio_id in portfolio_ids:
        try:
            first = first_live_day(state, portfolio_id)
            run = replay.run(state, portfolio_id, first, day) if first else NO_RUN
            if first is None or isinstance(run, str):
                continue
            splits = split_record(
                state,
                portfolio_id,
                run,
                LakeGapMarket(lake, _base_currency(state, portfolio_id)),
                first_day=first,
                fx_loader=lake_fx_loader(lambda: nullcontext(lake)),
                clock=clock,
            )
            alert_return_gap(state, portfolio_id, splits, alert, publish)
        except Exception as exc:
            _log.error("live.gap_split_failed", portfolio_id=portfolio_id, error=str(exc))

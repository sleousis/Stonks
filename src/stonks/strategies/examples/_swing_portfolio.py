"""Portfolio risk of the ``investments_swing`` playbook engine
(docs/strategies/investments-swing.md, design section 4.3).

:func:`portfolio_check` runs before each new entry, after sizing:

- **Monthly budget** (Elder's 6%, a ceiling, R-3000-1, R-816-2, R-9-1,
  R-2894-1): losses realised on losing trades this month, plus the open
  risk to the current stops (``shares x max(fill - stop, 0)`` plus
  costs), plus the new trade's risk must stay at or under
  ``monthly_risk_cap`` times the month's starting equity. Profits do not
  erase the record of losing trades. Once realised losses alone reach the
  cap, entries pause for the rest of the month.
- **Loss pause** (R-3162-1, R-3184-1): after ``loss_pause_after``
  consecutive losing trades, no new entries for ``loss_pause_sessions``
  sessions (the length is an assumption). A pause never touches the
  management of open positions.
- **Sector count** (R-557-1, an option, off by default): at most
  ``max_per_sector`` positions per sector ETF.
- **Correlation** (R-17-1, R-1067-1, R-4395-1): the 63 session return
  correlation with each holding is reported (:func:`correlations`), never
  capped: the source says not to invent a fixed cap.

:class:`RiskLedger` records the strategy's own buys and sells within one
run (R-3006-1, R-3948-1). A paper or live book loads a fresh instance each
day, so it never has that record. With ``risk_memory=none`` (the default)
every check reads only what both a backtest and a book know: the open
risk to the current stops and today's equity. The realised-loss part of
the monthly budget and the loss pause then report "unavailable" and never
block, so the lab validates exactly what ships (P21). ``risk_memory=run``
adds the in-run record; it acts in backtests only.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from stonks.core.timeutil import as_datetime
from stonks.strategies.examples._swing_data import Spec, closes_matrix
from stonks.strategies.examples._swing_types import GateResult, Outcome, Plan, SectorView

__all__ = [
    "RiskLedger",
    "correlations",
    "portfolio_check",
    "portfolio_classic_values",
    "portfolio_params",
]

SPEC = Spec(
    (
        "monthly_risk_cap",
        "float",
        0.06,
        0.0,
        (0.0, 0.2),
        "Monthly risk ceiling over month-start equity (Elder 6%); 0 disables it.",
    ),
    (
        "loss_pause_after",
        "int",
        3,
        0,
        (0, 10),
        "Consecutive losing trades that pause new entries; 0 disables it.",
    ),
    ("loss_pause_sessions", "int", 5, 5, (1, 30), "Sessions a loss pause lasts."),
    (
        "risk_memory",
        "categorical",
        "none",
        "none",
        ["none", "run"],
        "none: the checks read only what a paper or live book also knows (open "
        "risk, today's equity); run: also the in-run record of realised losses, "
        "month-start equity and losing streaks (backtests only).",
    ),
    (
        "max_per_sector",
        "int",
        0,
        0,
        (0, 10),
        "Most positions per sector ETF; 0 disables it.",
    ),
)


def portfolio_params() -> list[Any]:
    return SPEC.list()


def portfolio_classic_values() -> dict[str, Any]:
    return SPEC.classic_values()


def _day(at: Any) -> date:
    return as_datetime(at).date()


def _month(at: Any) -> tuple[int, int]:
    d = _day(at)
    return d.year, d.month


@dataclass
class _Lot:
    qty: float
    cost: float  # average fill
    stop: float


@dataclass
class _Closed:
    day: date
    pnl: float


@dataclass
class RiskLedger:
    """The strategy's own fills within a run (module doc)."""

    lots: dict[str, _Lot] = field(default_factory=dict)
    closed: list[_Closed] = field(default_factory=list)
    month_equity: dict[tuple[int, int], float] = field(default_factory=dict)
    first_day: date | None = None

    def _seen(self, at: Any) -> None:
        d = _day(at)
        if self.first_day is None or d < self.first_day:
            self.first_day = d

    def record_buy(self, ticker: str, qty: float, price: float, stop: float, at: Any) -> None:
        self._seen(at)
        if qty <= 0 or not math.isfinite(price):
            return
        lot = self.lots.get(ticker)
        if lot is None:
            self.lots[ticker] = _Lot(qty, price, stop)
            return
        total = lot.qty + qty
        lot.cost = (lot.cost * lot.qty + price * qty) / total
        lot.qty = total
        lot.stop = max(lot.stop, stop)  # an add raises the stop, never lowers it

    def update_stop(self, ticker: str, stop: float) -> None:
        lot = self.lots.get(ticker)
        if lot is not None and math.isfinite(stop):
            lot.stop = max(lot.stop, stop)

    def record_sell(self, ticker: str, qty: float, price: float, at: Any) -> None:
        self._seen(at)
        lot = self.lots.get(ticker)
        if lot is None or qty <= 0 or not math.isfinite(price):
            return
        sold = min(qty, lot.qty)
        self.closed.append(_Closed(_day(at), (price - lot.cost) * sold))
        lot.qty -= sold
        if lot.qty <= 1e-9:
            del self.lots[ticker]

    def month_start_equity(self, at: Any, equity_now: float) -> float:
        """The first equity seen in ``at``'s month (stored on first call)."""
        self._seen(at)
        key = _month(at)
        if key not in self.month_equity and math.isfinite(equity_now):
            self.month_equity[key] = equity_now
        return self.month_equity.get(key, equity_now)

    def realised_loss_this_month(self, at: Any) -> float | None:
        """Gross losses of sales this month (a positive number); ``None``
        when the ledger has no history before ``at``'s day (a fresh
        instance cannot know the month's earlier losses)."""
        d = _day(at)
        if not self.closed and (self.first_day is None or self.first_day >= d):
            return None
        key = _month(at)
        return float(
            sum(-c.pnl for c in self.closed if (c.day.year, c.day.month) == key and c.pnl < 0)
        )

    def consecutive_losses(self, at: Any) -> tuple[int, Any]:
        """``(count, day of the last loss)`` of the losing sales at the end
        of the history up to ``at``."""
        d = _day(at)
        count, last = 0, None
        for c in reversed([c for c in self.closed if c.day <= d]):
            if c.pnl >= 0:
                break
            count += 1
            last = last or c.day
        return count, last


def _open_risk(
    held: Mapping[str, Outcome],
    ledger: RiskLedger,
    positions: Mapping[str, float] | None,
    bps: float,
) -> float:
    total = 0.0
    names = set(held) | set(ledger.lots)
    for t in names:
        lot = ledger.lots.get(t)
        out = held.get(t)
        h = out.held if out is not None and out.long else None
        qty = positions.get(t) if positions is not None and t in positions else None
        if qty is None and lot is not None:
            qty = lot.qty
        if not qty or qty <= 0:
            continue
        fill = h.fill if h is not None else (lot.cost if lot is not None else None)
        stop = h.stop if h is not None else (lot.stop if lot is not None else None)
        if fill is None or stop is None:
            continue
        if lot is not None:
            stop = max(stop, lot.stop)
        cost = (fill + stop) * bps / 1e4
        total += qty * (max(fill - stop, 0.0) + cost)
    return total


def portfolio_check(
    plan: Plan,
    shares: int,
    held: Mapping[str, Outcome],
    ledger: RiskLedger,
    equity: float,
    at: Any,
    params: Mapping[str, Any],
    sectors: SectorView,
    *,
    ticker: str | None = None,
    positions: Mapping[str, float] | None = None,
) -> GateResult:
    """``pass`` or ``fail`` for one new entry of ``shares`` (module doc).
    ``positions`` (held share counts) refines the open risk when the
    ledger did not see the buys (a fresh instance)."""
    notes: list[str] = []
    value: dict[str, Any] = {}
    bps = float(params.get("rr_cost_bps", 0.0))
    cap = float(SPEC.get(params, "monthly_risk_cap"))
    memory = str(SPEC.get(params, "risk_memory")) == "run"
    if cap > 0:
        start = ledger.month_start_equity(at, equity) if memory else equity
        budget = cap * start
        realised = ledger.realised_loss_this_month(at) if memory else None
        if realised is None:
            notes.append("realised losses unavailable: open risk only")
            realised = 0.0
        open_risk = _open_risk(held, ledger, positions, bps)
        cost = (plan.max_entry + plan.stop) * bps / 1e4
        new = shares * (max(plan.max_entry - plan.stop, 0.0) + cost)
        value.update(budget=budget, realised=realised, open_risk=open_risk, new=new)
        if realised >= budget:
            return GateResult("fail", value, "monthly risk budget used: paused this month")
        if realised + open_risk + new > budget + 1e-9:
            return GateResult("fail", value, "over the monthly risk budget")
    after = int(SPEC.get(params, "loss_pause_after"))
    if after > 0 and not memory:
        notes.append("loss history unavailable: no loss pause")
    elif after > 0:
        count, last = ledger.consecutive_losses(at)
        value["consecutive_losses"] = count
        if count >= after and last is not None:
            gone = int(np.busday_count(np.datetime64(last, "D"), np.datetime64(_day(at), "D")))
            if gone < int(SPEC.get(params, "loss_pause_sessions")):
                return GateResult("fail", value, "loss pause after consecutive losses")
    most = int(SPEC.get(params, "max_per_sector"))
    if most > 0 and ticker is not None:
        etf = sectors.ticker_etf.get(ticker)
        if etf is not None:
            same = sum(
                1
                for t, o in held.items()
                if t != ticker and o.long and sectors.ticker_etf.get(t) == etf
            )
            value["same_sector"] = same
            if same >= most:
                return GateResult("fail", value, f"already {same} positions in {etf}")
    return GateResult("pass", value, "; ".join(notes))


def correlations(
    cache: Any, ticker: str, holdings: Sequence[str], as_of: Any, n: int = 63
) -> dict[str, float]:
    """``{holding: correlation}`` of 63 session daily returns with
    ``ticker`` (report only, never a cap)."""
    names = [ticker, *[h for h in holdings if h != ticker]]
    m = closes_matrix(cache, names, as_of, n + 1, min_bars=n + 1)
    if ticker not in m.names or len(m.names) < 2:
        return {}
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.diff(np.log(m.closes), axis=1)
    base = r[m.names.index(ticker)]
    out: dict[str, float] = {}
    for i, name in enumerate(m.names):
        if name == ticker:
            continue
        c = np.corrcoef(base, r[i])[0, 1]
        if math.isfinite(c):
            out[name] = float(c)
    return out

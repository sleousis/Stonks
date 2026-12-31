"""PeriodReportService: one portfolio over one month, quarter or year
(REQ-BOOKS-PNL-13), for the print-ready page and the CSV file.

- **Returns** are the labelled TWR and MWR over the period's own values
  (:mod:`stonks.insights.labels`), next to the benchmark over the same dates.
- **Realised** P&L is the journal's closed legs with an exit in the period,
  fees in and dividends out, so it adds up with the dividends line.
  **Unrealised** P&L is the legs still open at the period's end, at the last
  close on or before it.
- **Fees** are the commissions of every fill in the period plus the fee rows
  a broker sync or an import brought. **Dividends** are net of withholding.
- Money is converted to the portfolio's base currency at each day's stored
  rate. A currency with no rate leaves the figure empty and names itself: a
  partial sum is never shown as the total.
- A report covers one return series. When the portfolio moved between paper
  and real money inside the period, it starts at the move (REQ-BOOKS-INT-1).

Callers resolve ``portfolio_id`` through ``PortfolioService.resolve`` first.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from typing import Any

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.insights import DEFAULT_BENCHMARK, benchmark_closes, return_segments
from stonks.connections.activity_match import matched_import_ids
from stonks.connections.outside_trades import outside_trades
from stonks.core.options import is_option_id, parse_contract_id
from stonks.fx import FxRates, RatesUsed, load_fx_rates
from stonks.fx.units import price_scales, quote_scale
from stonks.insights.benchmark import benchmark_return
from stonks.insights.flows import flows_or_missing, lake_fx_loader
from stonks.insights.labels import return_figures
from stonks.insights.models import ReturnFigure
from stonks.insights.period_report import PeriodKind, ReportPeriod, parse_period, period_points
from stonks.insights.returns import Flow, largest_drawdown, net_flows, unconfirmed
from stonks.insights.series import SeriesKind, series_of
from stonks.journal.ledger_cache import LEDGERS
from stonks.journal.trips import (
    JournalTrade,
    Ledger,
    build_trades,
    openings_in_trade_currency,
)
from stonks.production.pnl import load_pnl
from stonks.store.bars import prices_relation


class PeriodBenchmarkView(BaseModel):
    ticker: str
    value: float = Field(description="Its return, dividends in (adjusted closes).")
    start_day: date = Field(description="The close day behind the start.")
    end_day: date = Field(description="The close day behind the end.")


class PeriodReportView(BaseModel):
    portfolio_id: str
    portfolio_name: str
    period: str = Field(description="2026-03, 2026-Q1 or 2026.")
    kind: PeriodKind
    start: date = Field(description="The period's first calendar day.")
    end: date = Field(description="The period's last calendar day.")
    complete: bool = Field(description="False while the period is still running.")
    series: SeriesKind = Field(description="paper, or live (real money).")
    currency: str = Field(description="The base currency every amount is in.")
    first_day: date | None = Field(
        description="The day of the opening value: the last one before the period, or the "
        "first one inside it. Null without values."
    )
    last_day: date | None = Field(description="The day of the closing value.")
    start_value: float | None
    end_value: float | None
    returns: list[ReturnFigure] = Field(
        description="TWR and MWR with their dates. A figure that cannot be measured is left out."
    )
    benchmark: PeriodBenchmarkView | None = Field(
        description="The benchmark over the same dates, null without prices for them."
    )
    net_flows: float | None = Field(description="Deposits less withdrawals between those days.")
    realised: float | None = Field(
        description="P&L of trades closed in the period, fees in and dividends left out. Null "
        "when a currency has no rate (see fx_missing)."
    )
    unrealised: float | None = Field(
        description="P&L of the positions open at the period's end, at the latest close."
    )
    fees: float | None = Field(description="Commissions and other fees paid, a positive number.")
    dividends: float | None = Field(description="Dividends received, net of withholding.")
    largest_drawdown: float | None = Field(
        description="The worst fall from a peak inside the period, <= 0, deposits and "
        "withdrawals taken out."
    )
    drawdown_peak_day: date | None = None
    drawdown_low_day: date | None = None
    prices_as_of: date | None = Field(
        description="The oldest close behind the unrealised figure (REQ-BOOKS-X-12)."
    )
    fx_first_day: date | None = Field(
        description="The oldest exchange rate day used, null when none was needed."
    )
    fx_last_day: date | None = Field(description="The newest one.")
    fx_stale_day: date | None = Field(
        default=None,
        description="The oldest exchange rate day behind the amounts that is more than 5 business "
        "days older than the day it converts; null when every rate is fresh (REQ-BOOKS-ST-3).",
    )
    fx_missing: list[str] = Field(default_factory=list)
    unpriced: list[str] = Field(
        default_factory=list,
        description="Open positions with no close in their currency, left out of unrealised P&L "
        "(REQ-BOOKS-ST-2).",
    )
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class _Amount:
    day: date
    amount: float
    currency: str


class _Converter:
    """Sums amounts in the base currency, keeping the rate days used and
    every currency that had none."""

    def __init__(self, base: str, fx: FxRates) -> None:
        self._base, self.rates = base, RatesUsed(fx)
        self.missing: set[str] = set()

    def total(self, amounts: Iterable[_Amount]) -> float | None:
        total, whole = 0.0, True
        for a in amounts:
            if a.currency == self._base:
                total += a.amount
                continue
            value = self.rates.convert(a.amount, a.currency, self._base, a.day)
            if value is None:
                self.missing.add(a.currency)
                whole = False
                continue
            total += value
        return total if whole else None


@dataclass(frozen=True)
class _Market:
    #: Each ticker's currency as the lake has it (``GBX`` for pence).
    raw: Mapping[str, str]
    #: The last close on or before the period's end, in the major unit.
    closes: Mapping[str, tuple[date, float]]
    fx: FxRates

    def currency(self, ticker: str, base: str) -> str:
        contract = parse_contract_id(ticker) if is_option_id(ticker) else None
        raw = self.raw.get(contract.underlying if contract else ticker)
        if not raw:
            return contract.currency if contract else base
        return raw.upper() if quote_scale(raw) == 1.0 else _major(raw)


class PeriodReportService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] | None = None) -> None:
        self._ctx = context
        self._clock = clock or (lambda: datetime.now(UTC))

    def report(
        self, portfolio_id: str, period: str, *, benchmark: str | None = None
    ) -> PeriodReportView:
        try:
            wanted = parse_period(period)
        except ValueError as exc:
            raise ValidationError(str(exc)) from None
        today = self._clock().date()
        if wanted.start > today:
            raise ValidationError(f"{wanted.key} has not started yet")
        bench = (benchmark or DEFAULT_BENCHMARK).strip().upper()
        last = min(wanted.end, today)
        with self._ctx.state() as state:
            book = state.sql(
                "SELECT name, kind, base_currency FROM portfolios WHERE id = ?", [portfolio_id]
            )[0]
            base = str(book["base_currency"] or "USD").upper()
            history = [(r.day, r.total_value) for r in load_pnl(state, portfolio_id=portfolio_id)]
            found, flow_missing = flows_or_missing(
                state, portfolio_id, fx_loader=lake_fx_loader(self._ctx.lake)
            )
            segment = series_of(return_segments(state, portfolio_id), last)
            ledger = LEDGERS.ledger(state, str(self._ctx.settings.state.path), portfolio_id)
            first = max(wanted.start, segment.start) if segment.start else wanted.start
            fees = _fees(state, portfolio_id, first, last)
            dividends = _dividends(state, portfolio_id, str(book["kind"]), first, last)
        notes: list[str] = []
        if segment.start and segment.start > wanted.start:
            kind = "real money" if segment.kind == "live" else "paper trading"
            notes.append(
                f"The portfolio moved to {kind} on {segment.start.isoformat()}, so this report "
                "covers the period from that day."
            )
        points = period_points(segment.points(history), first, last)
        if len(points) < 2:
            notes.append("Not enough history in this period for a return.")
        if flow_missing:
            notes.append(
                f"Returns are left out until an exchange rate for a {flow_missing} deposit or "
                "withdrawal is loaded."
            )
        trimmed = _until(ledger, last)
        tickers = {f.ticker for f in trimmed.fills} | {t for _, _, _, t in (*fees, *dividends) if t}
        currencies = {c for _, _, c, _ in (*fees, *dividends) if c} | {
            f.currency for f in trimmed.fills if f.currency
        }
        market = self._market(tickers, currencies, base, last)
        convert = _Converter(base, market.fx)

        def amounts(rows: Sequence[_Row], *, raw: bool = False) -> list[_Amount]:
            out = []
            for day, amount, currency, ticker in rows:
                own = market.raw.get(ticker or "") if raw else None
                ccy = currency or own or (market.currency(ticker, base) if ticker else base)
                out.append(_Amount(day, amount, ccy))
            return out

        trimmed = openings_in_trade_currency(trimmed, market.fx)
        trades, unpriced = self._trades(trimmed, market, base, last)
        closed = _closed(trades, first, last, base)
        still = [
            _Amount(last, t.pnl - t.dividends, t.currency or base) for t in trades if t.is_open
        ]
        if unpriced:
            notes.append(
                f"{', '.join(unpriced)}: no close in the trade's currency, so left out of "
                "unrealised P&L."
            )
        realised, unrealised = convert.total(closed), convert.total(still)
        fee_total = convert.total(amounts(fees))
        dividend_total = convert.total(amounts(dividends, raw=True))
        missing = sorted({*convert.missing, *({flow_missing} if flow_missing else ())})
        if convert.missing:
            notes.append(
                f"Figures with {', '.join(sorted(convert.missing))} amounts are empty until an "
                "exchange rate is loaded."
            )
        flows: list[Flow] = found or []
        open_moves = unconfirmed(points, flows)
        if open_moves:
            days = ", ".join(sorted({f.day.isoformat() for f in open_moves}))
            notes.append(
                f"Not final: cash went up on {days} and is not confirmed as a deposit. It is left"
                " out of the returns."
            )
        fall = None if flow_missing else largest_drawdown(points, flows)
        bench_view = self._benchmark(bench, points)
        if bench_view is None and len(points) > 1:
            notes.append(f"No prices for the benchmark {bench} over these dates.")
        marked = [t.mark_date for t in trades if t.is_open and t.mark_date]
        return PeriodReportView(
            portfolio_id=portfolio_id,
            portfolio_name=str(book["name"]),
            period=wanted.key,
            kind=wanted.kind,
            start=wanted.start,
            end=wanted.end,
            complete=wanted.end < today,
            series=segment.kind,
            currency=base,
            first_day=points[0][0] if points else None,
            last_day=points[-1][0] if points else None,
            start_value=points[0][1] if points else None,
            end_value=points[-1][1] if points else None,
            returns=[] if flow_missing else return_figures(points, flows),
            benchmark=bench_view,
            net_flows=None if flow_missing else net_flows(points, flows),
            realised=realised,
            unrealised=unrealised,
            fees=fee_total,
            dividends=dividend_total,
            largest_drawdown=fall[0] if fall else None,
            drawdown_peak_day=fall[1] if fall and fall[0] < 0 else None,
            drawdown_low_day=fall[2] if fall and fall[0] < 0 else None,
            prices_as_of=min(marked) if marked else None,
            fx_first_day=convert.rates.first,
            fx_last_day=convert.rates.last,
            fx_stale_day=convert.rates.stale,
            fx_missing=missing,
            unpriced=unpriced,
            notes=notes,
        )

    def realised(self, portfolio_id: str, start: date, end: date) -> float | None:
        """The realised P&L a report over ``[start, end]`` prints, in the
        base currency, for the nightly agreement check (REQ-BOOKS-PNL-16)."""
        with self._ctx.state() as state:
            [book] = state.sql("SELECT base_currency FROM portfolios WHERE id = ?", [portfolio_id])
            ledger = LEDGERS.ledger(state, str(self._ctx.settings.state.path), portfolio_id)
        base = str(book["base_currency"] or "USD").upper()
        trimmed = _until(ledger, end)
        market = self._market(
            {f.ticker for f in trimmed.fills},
            {f.currency for f in trimmed.fills if f.currency},
            base,
            end,
        )
        trimmed = openings_in_trade_currency(trimmed, market.fx)
        trades, _ = self._trades(trimmed, market, base, end)
        return _Converter(base, market.fx).total(_closed(trades, start, end, base))

    def csv(self, portfolio_id: str, period: str, *, benchmark: str | None = None) -> str:
        """The report as one row per figure: what it is, its value and unit,
        and the dates it covers. An empty value could not be measured."""
        from stonks.app.exports import to_csv

        r = self.report(portfolio_id, period, benchmark=benchmark)
        days = (r.first_day, r.last_day)
        covered = (r.start, r.end)
        found = {f.method: f for f in r.returns}
        rows: list[tuple[Any, ...]] = [
            ("start_value", r.start_value, r.currency, r.first_day, r.first_day, ""),
            ("end_value", r.end_value, r.currency, r.last_day, r.last_day, ""),
        ]
        for method in ("TWR", "MWR"):
            figure = found.get(method)
            basis = "annualized" if figure and figure.annualized else "not annualized"
            rows.append((method, figure.value if figure else None, "ratio", *days, basis))
        b = r.benchmark
        rows += [
            (
                f"benchmark {b.ticker}" if b else "benchmark",
                b.value if b else None,
                "ratio",
                b.start_day if b else None,
                b.end_day if b else None,
                "not annualized, dividends in",
            ),
            ("net_flows", r.net_flows, r.currency, *days, "deposits less withdrawals"),
            ("realised_pnl", r.realised, r.currency, *covered, "fees in, dividends out"),
            ("unrealised_pnl", r.unrealised, r.currency, r.prices_as_of, r.end, "at the close"),
            ("fees", r.fees, r.currency, *covered, ""),
            ("dividends", r.dividends, r.currency, *covered, "net of withholding"),
            (
                "largest_drawdown",
                r.largest_drawdown,
                "ratio",
                r.drawdown_peak_day or r.first_day,
                r.drawdown_low_day or r.last_day,
                "deposits and withdrawals left out",
            ),
            ("exchange_rates", None, "", r.fx_first_day, r.fx_last_day, "days of the rates used"),
            ("series", None, "", *covered, r.series),
        ]
        rows += [("note", None, "", None, None, n) for n in r.notes]
        return to_csv(("figure", "value", "unit", "from", "to", "basis"), rows)

    # ---- reads ---------------------------------------------------------------------

    def _benchmark(
        self, ticker: str, points: Sequence[tuple[date, float]]
    ) -> PeriodBenchmarkView | None:
        if len(points) < 2:
            return None
        start, end = points[0][0], points[-1][0]
        with self._ctx.lake() as lake:
            closes = benchmark_closes(lake, ticker, start, end)
        got = benchmark_return(closes, start, end)
        if got is None:
            return None
        return PeriodBenchmarkView(
            ticker=ticker, value=got.value, start_day=got.start_day, end_day=got.end_day
        )

    def _market(self, tickers: set[str], currencies: set[str], base: str, end: date) -> _Market:
        # an option trades in its underlying's currency
        under = {parse_contract_id(t).underlying for t in tickers if is_option_id(t)}
        names = sorted(tickers | under)
        raw: dict[str, str] = {}
        closes: dict[str, tuple[date, float]] = {}
        fx = FxRates([])
        with self._ctx.lake() as lake:
            if names:
                cur = lake.sql(
                    "SELECT id, currency FROM instruments WHERE id = ANY(?)"
                    " AND currency IS NOT NULL",
                    [names],
                )
                raw = {str(i): str(c) for i, c in zip(cur["id"], cur["currency"], strict=True)}
                scales = price_scales(lake, names)
                df = lake.sql(
                    "SELECT ticker, max(date) AS day, arg_max(close, date) AS close"
                    f" FROM {prices_relation(lake, names)}"
                    " WHERE ticker = ANY(?) AND date <= ? AND close IS NOT NULL GROUP BY ticker",
                    [names, end],
                )
                for r in df.to_dict("records"):
                    when = r["day"]
                    day = when.date() if isinstance(when, datetime) else when
                    scale = scales.get(str(r["ticker"]), 1.0)
                    closes[str(r["ticker"])] = (day, float(r["close"]) * scale)
            needed = {*raw.values(), *currencies}
            if any(c.upper() != base for c in needed):
                fx = load_fx_rates(lake, {*needed, base}, end=end)
        return _Market(raw=raw, closes=closes, fx=fx)

    @staticmethod
    def _trades(
        ledger: Ledger, market: _Market, base: str, end: date
    ) -> tuple[list[JournalTrade], list[str]]:
        """The journal's legs at the end of ``end`` with their currency and
        mark day set, less the open ones nothing can price (named)."""
        own = {
            f.ticker: f.currency.upper()
            for f in ledger.fills
            if f.currency and f.currency.upper() != market.currency(f.ticker, base)
        }
        marks = {t: c for t, (_, c) in market.closes.items() if t not in own}
        now = datetime.combine(end, time.max, UTC)
        out: list[JournalTrade] = []
        unpriced: set[str] = set()
        for t in build_trades(ledger, bars=None, now=now, marks=marks):
            if t.is_open and t.ticker not in marks:
                unpriced.add(t.ticker)
                continue
            out.append(
                replace(
                    t,
                    currency=(t.currency or market.currency(t.ticker, base)).upper(),
                    mark_date=market.closes[t.ticker][0] if t.is_open else None,
                )
            )
        return out, sorted(unpriced)


#: (day, amount, its currency when the source says one, ticker)
_Row = tuple[date, float, str | None, str | None]


def _closed(trades: Iterable[JournalTrade], start: date, end: date, base: str) -> list[_Amount]:
    """What the legs that closed in ``[start, end]`` made, dividends out."""
    return [
        _Amount(t.exit_at.date(), t.pnl - t.dividends, t.currency or base)
        for t in trades
        if t.exit_at is not None and start <= t.exit_at.date() <= end
    ]


def _major(raw: str) -> str:
    from stonks.fx import normalize_currency

    return normalize_currency(raw)[0]


def _until(ledger: Ledger, end: date) -> Ledger:
    """``ledger`` as it stood at the end of ``end``."""
    return Ledger(
        fills=tuple(f for f in ledger.fills if f.filled_at.date() <= end),
        orders=ledger.orders,
        corporate_actions=tuple(a for a in ledger.corporate_actions if a.timestamp.date() <= end),
        settlements=ledger.settlements,
    )


def _fees(state: Any, portfolio_id: str, start: date, end: date) -> list[_Row]:
    """Every commission and fee paid in ``[start, end]``, positive."""
    rows: list[_Row] = [
        (date.fromisoformat(str(r["filled_at"])[:10]), float(r["fee"]), r["fee_currency"],
         str(r["ticker"]))
        for r in state.sql(
            "SELECT f.filled_at, f.fee, f.fee_currency, f.ticker FROM fills f"
            " JOIN orders o ON o.client_id = f.order_client_id"
            " WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ? AND f.fee IS NOT NULL"
            " AND f.fee != 0",
            [portfolio_id],
        )
    ]  # fmt: skip
    rows += [
        (t.traded_at.date(), t.fee, t.currency, t.symbol)
        for t in outside_trades(state, portfolio_id)
        if t.fee
    ]
    # a fee row takes cash out (negative), a refund brings it back
    rows += [(d, -a, c, None) for d, a, c, _ in _activities(state, portfolio_id, "fee")]
    return [r for r in rows if start <= r[0] <= end]


def _dividends(state: Any, portfolio_id: str, kind: str, start: date, end: date) -> list[_Row]:
    """Dividends of ``[start, end]``, net. A simulated book's come from the
    ledger of corporate actions, a broker's and an import's from their rows."""
    rows = _activities(state, portfolio_id, "dividend")
    if kind != "broker":
        rows += [
            (date.fromisoformat(str(r["ex_date"])[:10]), float(r["cash_delta"]), None, r["ticker"])
            for r in state.sql(
                "SELECT ticker, ex_date, cash_delta FROM corporate_action_ledger"
                " WHERE portfolio_id = ? AND kind = 'dividend' AND cash_delta IS NOT NULL",
                [portfolio_id],
            )
        ]
    return [r for r in rows if start <= r[0] <= end]


def _activities(state: Any, portfolio_id: str, kind: str) -> list[_Row]:
    """A broker sync's and an import's cash rows of ``kind``, each once."""
    doubled = matched_import_ids(state, portfolio_id)
    return [
        (
            date.fromisoformat(str(r["trade_date"])[:10]),
            float(r["amount"]),
            str(r["currency"]).upper() if r["currency"] else None,
            r["ticker"],
        )
        for r in state.sql(
            "SELECT id, trade_date, amount, currency, ticker FROM broker_activities"
            " WHERE portfolio_id = ? AND kind = ? AND amount IS NOT NULL"
            " AND trade_date IS NOT NULL ORDER BY trade_date, id",
            [portfolio_id, kind],
        )
        if int(r["id"]) not in doubled
    ]


__all__ = [
    "PeriodBenchmarkView",
    "PeriodReportService",
    "PeriodReportView",
    "ReportPeriod",
]

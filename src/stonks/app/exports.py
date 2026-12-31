"""ExportService: CSV downloads (roadmap 13.12).

Orders, fills, the trade journal (orders and their costs), the round trips
of the journal with their legs, R, excursions and reviews, portfolio
snapshots, daily P&L, positions and cash flows of one of the caller's
portfolios, the lab's trial results, and a universe's members on a date and
its membership spans (REQ-UNIV-SET-21). The portfolio is
resolved against the caller by the route (``PortfolioService.resolve``), so
another person's book is a 404. Trial results need ``lab.run``, like the
trial ledger.

Every file is plain RFC 4180 CSV with a header row, UTF-8, newest rows first
where the screen shows them that way. Text that a spreadsheet would read as
a formula (``=``, ``+``, ``-``, ``@``, tab or carriage return first) is
prefixed with ``'`` (:func:`stonks.core.csv_cells.escape_formula`).

A file holds :data:`MAX_EXPORT_ROWS` rows at most. A longer history keeps
the newest rows, and the :class:`CsvExport` says it was cut and which days
it holds, so the file name and the screen can say so (REQ-BOOKS-X-14).
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from stonks.app.context import AppContext
from stonks.app.orders import OrdersService
from stonks.app.portfolio import PortfolioService
from stonks.app.tca import TcaService
from stonks.app.universes import UniverseService
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.csv_cells import escape_formula
from stonks.insights.flows import flows_or_missing, lake_fx_loader
from stonks.insights.returns import twr_index
from stonks.production.pnl import load_pnl

ExportKind = Literal[
    "orders",
    "fills",
    "journal",
    "round-trips",
    "snapshots",
    "pnl",
    "period-report",
    "positions",
    "cash-flows",
    "lab-trials",
    "universe-members",
    "universe-history",
]

#: Rows in one file at most; a longer history is cut to the newest rows.
MAX_EXPORT_ROWS = 100_000
_PAGE = 5_000


def _cell(value: Any) -> Any:
    """One CSV cell in the fixed machine format (REQ-QUAL-I18N-4): numbers
    as Python writes them (dot decimal, no grouping), times as ISO 8601 in
    UTC (a time with no zone is UTC, as the stores keep it), never the
    person's region format."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        at = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return at.isoformat().replace("+00:00", "Z")
    if isinstance(value, (dict, list)):
        value = json.dumps(value, sort_keys=True, default=str)
    return escape_formula(value)


@dataclass(frozen=True)
class CsvExport:
    """One export file: the CSV text, its row count, and when the row cap
    cut it, the first and last day of the rows it holds."""

    body: str
    rows: int = 0
    cut: tuple[date, date] | None = None


def _day(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _export[T](
    header: Sequence[str],
    items: Sequence[T],
    cut: bool,
    row: Callable[[T], Sequence[Any]],
    day: Callable[[T], Any],
) -> CsvExport:
    span = None
    if cut:
        days = [_day(v) for v in (day(i) for i in items) if v not in (None, "")]
        span = (min(days), max(days)) if days else None
    return CsvExport(to_csv(header, (row(i) for i in items)), len(items), span)


def to_csv(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    return buf.getvalue()


def filename(
    kind: ExportKind,
    scope: str,
    today: date | None = None,
    cut: tuple[date, date] | None = None,
) -> str:
    """``stonks-<kind>-<portfolio or all>-<YYYY-MM-DD>.csv``, safe for a
    Content-Disposition header. A file the row cap cut ends with
    ``-cut-<first day>-to-<last day>``."""
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in scope)[:64] or "all"
    name = f"stonks-{kind}-{safe}-{(today or datetime.now(UTC).date()).isoformat()}"
    if cut is not None:
        name += f"-cut-{cut[0].isoformat()}-to-{cut[1].isoformat()}"
    return f"{name}.csv"


class ExportService:
    def __init__(self, context: AppContext, portfolio: PortfolioService) -> None:
        self._ctx = context
        self._portfolio = portfolio
        self._orders = OrdersService(context)
        self._tca = TcaService(context)

    def orders(self, portfolio_id: str) -> CsvExport:
        header = [
            "client_id",
            "created_at",
            "updated_at",
            "strategy_id",
            "ticker",
            "side",
            "quantity",
            "order_type",
            "limit_price",
            "status",
            "status_reason",
            "tick_id",
            "broker_order_id",
            # what was asked for: order_type and limit_price are as it was sent
            "asked_order_type",
            "asked_limit_price",
            "price_limit",
        ]
        rows, cut = self._paged(
            lambda limit, offset: (
                self._orders.orders(limit=limit, offset=offset, portfolio_id=portfolio_id).items
            )
        )
        return _export(
            header, rows, cut, lambda o: [getattr(o, h) for h in header], lambda o: o.created_at
        )

    def fills(self, portfolio_id: str) -> CsvExport:
        header = [
            "id",
            "filled_at",
            "order_client_id",
            "ticker",
            "side",
            "quantity",
            "price",
            "fee",
            "fee_currency",
            "fee_fx_rate",
            "tick_id",
        ]
        rows, cut = self._paged(
            lambda limit, offset: (
                self._orders.fills(limit=limit, offset=offset, portfolio_id=portfolio_id).items
            )
        )
        return _export(
            header, rows, cut, lambda f: [getattr(f, h) for h in header], lambda f: f.filled_at
        )

    def journal(self, portfolio_id: str) -> CsvExport:
        """Every order with its reason, costs and notes, the stage it was
        placed on, and its money in the base currency at the rate of its
        decision day (REQ-BOOKS-TCA-13). Without a rate those cells stay
        empty."""
        header = [
            "client_id",
            "created_at",
            "decided_at",
            "strategy_id",
            "ticker",
            "side",
            "quantity",
            "status",
            "status_reason",
            "trigger",
            "decision_price",
            "shortfall_bps",
            "total_cost_bps",
            "next_session_move_bps",
            "notes",
            "currency",
            "stage",
            "paper_or_live",
            "base_currency",
            "fx_rate",
            "fx_date",
            "filled_value_base",
            "shortfall_base",
            "opportunity_cost_base",
        ]
        entries, cut = self._paged(
            lambda limit, offset: self._tca.journal(portfolio_id, limit=limit, offset=offset).items
        )
        money = self._tca.money(portfolio_id, entries)
        return _export(
            header,
            entries,
            cut,
            lambda e: [
                e.client_id,
                e.created_at,
                e.decided_at,
                e.strategy_id,
                e.ticker,
                e.side,
                e.quantity,
                e.status,
                e.status_reason,
                e.trigger,
                e.decision_price,
                e.shortfall.is_bps if e.shortfall else None,
                e.shortfall.total_bps if e.shortfall else None,
                e.next_session_move_bps,
                " | ".join(n.note for n in e.notes),
                e.currency,
                (m := money[e.client_id]).stage,
                m.series,
                m.base_currency,
                m.fx_rate,
                m.fx_date.isoformat() if m.fx_date else None,
                m.filled_notional,
                m.shortfall,
                m.opportunity_cost,
            ],
            lambda e: e.created_at,
        )

    def round_trips(self, portfolio_id: str) -> CsvExport:
        """Every leg of every journal trade, open first then newest exit,
        with its R, excursions and review (REQ-BOOKS-JRN-16). The legs of
        one trade share its ``trade_id``."""
        from stonks.app.journal import JournalService

        header = [
            "trade_id",
            "leg_id",
            "ticker",
            "side",
            "status",
            "sleeve",
            "origin",
            "source",
            "series",
            "entry_at",
            "exit_at",
            "quantity",
            "entry_price",
            "exit_price",
            "price_date",
            "currency",
            "pnl",
            "pnl_base",
            "fx_date",
            "return_pct",
            "fees",
            "dividends",
            "holding_days",
            "stop_price",
            "risk_amount",
            "r_multiple",
            "mae_pct",
            "mfe_pct",
            "mae_r",
            "exit_efficiency",
            "exit_trigger",
            "playbook",
            "followed_plan",
            "tags",
            "mistakes",
            "review",
            "multiplier",
            "premium_to_shares",
        ]
        page = JournalService(self._ctx).trades(portfolio_id, limit=MAX_EXPORT_ROWS)
        return _export(
            header,
            page.items,
            page.total > len(page.items),
            lambda t: (
                [
                    t.trade_id,
                    t.leg_id,
                    t.ticker,
                    t.side,
                    "open" if t.is_open else "closed",
                    t.sleeve,
                    t.origin,
                    t.source,
                    t.series,
                    t.entry_at.isoformat(),
                    t.exit_at.isoformat() if t.exit_at else None,
                    t.quantity,
                    t.entry_price,
                    t.exit_price,
                    t.mark_date,
                    t.currency,
                    t.pnl,
                    t.pnl_base,
                    t.fx_date,
                    t.return_pct,
                    t.fees,
                    t.dividends,
                    t.holding_days,
                    t.stop_price,
                    t.risk_amount,
                    t.r_multiple,
                    t.mae_pct,
                    t.mfe_pct,
                    t.mae_r,
                    t.exit_efficiency,
                    t.exit_trigger,
                    t.playbook_name,
                    t.followed_plan,
                    " | ".join(t.tags),
                    " | ".join(t.mistakes),
                    t.review,
                    t.multiplier,
                    t.premium_to_shares,
                ]
            ),
            lambda t: t.exit_at or t.entry_at,
        )

    def snapshots(self, portfolio_id: str) -> CsvExport:
        header = ["id", "taken_at", "tick_id", "cash", "total_value", "positions"]
        rows, cut = self._paged(
            lambda limit, offset: (
                self._portfolio.snapshots(
                    limit=limit, offset=offset, portfolio_id=portfolio_id
                ).items
            )
        )
        return _export(
            header,
            rows,
            cut,
            lambda s: [s.id, s.taken_at.isoformat(), s.tick_id, s.cash, s.total_value, s.positions],
            lambda s: s.taken_at,
        )

    def pnl(self, portfolio_id: str, since: date | None = None) -> CsvExport:
        """One row per day. The changes are plain changes in value, deposits
        and withdrawals in them. The one return is the TWR, from the first
        row to its own, and its dates stand beside it (REQ-BOOKS-PNL-10)."""
        header = [
            "day",
            "total_value",
            "daily_change",
            "daily_change_pct",
            "change_since_start_pct",
            "drawdown",
            "days_elapsed",
            "twr_not_annualized",
            "twr_from",
            "twr_to",
            "currency",
        ]
        currency = self._portfolio.base_currency(portfolio_id)
        with self._ctx.state() as state:
            rows = load_pnl(state, since=since, portfolio_id=portfolio_id)
            flows, missing = flows_or_missing(
                state, portfolio_id, fx_loader=lake_fx_loader(self._ctx.lake)
            )
        # without a rate for a flow there is no TWR, never a guessed one
        index = None if missing else twr_index([(r.day, r.total_value) for r in rows], flows or [])
        growth = {day: value - 1.0 for day, value in (index or [])[1:]}
        first = rows[0].day.isoformat() if rows else None
        kept = rows[-MAX_EXPORT_ROWS:]
        return _export(
            header,
            kept,
            len(rows) > len(kept),
            lambda r: [
                r.day.isoformat(),
                r.total_value,
                r.daily_change,
                r.daily_return,
                r.cumulative_return,
                r.drawdown,
                r.days_elapsed,
                growth.get(r.day),
                first if r.day in growth else None,
                r.day.isoformat() if r.day in growth else None,
                currency,
            ],
            lambda r: r.day,
        )

    def period_report(
        self, portfolio_id: str, period: str, benchmark: str | None = None
    ) -> CsvExport:
        """One month, quarter or year of one portfolio (REQ-BOOKS-PNL-13)."""
        from stonks.app.period_report import PeriodReportService

        return CsvExport(
            PeriodReportService(self._ctx).csv(portfolio_id, period, benchmark=benchmark)
        )

    def positions(self, portfolio_id: str) -> CsvExport:
        """What the book holds at its latest snapshot, one row per position at
        the latest close and a last row for the cash, each with its
        currency (REQ-PORT-PNL-20)."""
        header = [
            "as_of",
            "kind",
            "ticker",
            "quantity",
            "currency",
            "price",
            "price_date",
            "market_value",
            "avg_cost",
            "cost_basis",
            "unrealized_pnl",
            "base_currency",
            "market_value_base",
        ]
        view = self._portfolio.current(portfolio_id)
        base = self._portfolio.base_currency(portfolio_id)
        as_of = view.taken_at.date().isoformat() if view.taken_at else None
        rows: list[list[Any]] = [
            [
                as_of,
                "position",
                p.ticker,
                p.quantity,
                # an instrument with no stored currency trades in the base one
                p.currency or base,
                p.price,
                p.price_date.isoformat() if p.price_date else None,
                p.market_value,
                p.avg_cost,
                p.cost_basis,
                p.unrealized_pnl,
                base,
                p.market_value_base,
            ]
            for p in view.positions
        ]
        cash = [as_of, "cash", None, view.cash, base, None, None, view.cash]
        rows.append([*cash, None, None, None, base, view.cash])
        return CsvExport(to_csv(header, rows), len(rows))

    def cash_flows(self, principal: Principal, portfolio_id: str) -> CsvExport:
        """Every deposit and withdrawal, oldest first (REQ-PORT-PNL-20). One
        made in another currency shows what was paid and the rate used."""
        from stonks.app.cash_flows import CashFlowService

        header = [
            "id",
            "flow_date",
            "kind",
            "amount",
            "currency",
            "original_amount",
            "original_currency",
            "fx_rate",
            "source",
            "reverses_id",
            "note",
        ]
        flows = CashFlowService(self._ctx).list(principal, portfolio_id)
        kept = flows[-MAX_EXPORT_ROWS:]
        return _export(
            header,
            kept,
            len(flows) > len(kept),
            lambda f: (
                [
                    f.id,
                    f.flow_date.isoformat(),
                    f.kind,
                    f.amount,
                    f.currency,
                    f.original_amount,
                    f.original_currency,
                    f.fx_rate,
                    f.source,
                    f.reverses_id,
                    f.note,
                ]
            ),
            lambda f: f.flow_date,
        )

    def lab_trials(self, principal: Principal, run_id: str | None = None) -> CsvExport:
        require(principal, Permission.LAB_RUN)
        header = [
            "run_id",
            "strategy_class",
            "started_at",
            "verdict",
            "trial_index",
            "status",
            "score",
            "n_bars",
            "params",
        ]
        where, params = ("WHERE r.id = ?", [run_id]) if run_id else ("", [])
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT r.id AS run_id, r.strategy_class, r.started_at, r.verdict,"
                " t.trial_index, t.status, t.score, t.n_bars, t.params_json"
                f" FROM lab_trials t JOIN lab_runs r ON r.id = t.run_id {where}"
                " ORDER BY r.started_at DESC, r.id DESC, t.trial_index LIMIT ?",
                [*params, MAX_EXPORT_ROWS + 1],
            )
        kept = rows[:MAX_EXPORT_ROWS]
        return _export(
            header,
            kept,
            len(rows) > len(kept),
            lambda r: [
                r["run_id"],
                r["strategy_class"],
                r["started_at"],
                r["verdict"],
                r["trial_index"],
                r["status"],
                r["score"],
                r["n_bars"],
                json.loads(r["params_json"] or "{}"),
            ],
            lambda r: r["started_at"],
        )

    # ---- universes (REQ-UNIV-SET-21) -------------------------------------------------

    def universe_members(
        self, principal: Principal, universes: UniverseService, universe_id: str, as_of: date | None
    ) -> tuple[CsvExport, date]:
        """The members on ``as_of`` (default today in UTC), and that date.
        404 for a universe the person may not see."""
        view = universes.members(universe_id, as_of, principal)
        kept = view.tickers[:MAX_EXPORT_ROWS]
        info = self._instruments(kept)
        export = _export(
            ["as_of", "ticker", "name", "exchange"],
            kept,
            len(view.tickers) > len(kept),
            lambda t: [view.as_of.isoformat(), t, *info.get(t, (None, None))],
            lambda t: view.as_of,
        )
        return export, view.as_of

    def universe_history(
        self, principal: Principal, universes: UniverseService, universe_id: str
    ) -> CsvExport:
        """Every membership span, latest change first. An empty ``joined``
        is from the start of the records, an empty ``left`` still a member."""
        spans, cut = self._paged(
            lambda limit, offset: (
                universes.history(
                    universe_id, ticker=None, limit=limit, offset=offset, principal=principal
                ).items
            )
        )
        info = self._instruments([s.ticker for s in spans])
        return _export(
            ["ticker", "name", "exchange", "joined", "left"],
            spans,
            cut,
            lambda s: [s.ticker, *info.get(s.ticker, (None, None)), s.start_date, s.end_date],
            lambda s: s.end_date or s.start_date,
        )

    def _instruments(self, tickers: Sequence[str]) -> dict[str, tuple[str | None, str | None]]:
        """``{ticker: (name, exchange)}`` for the tickers the lake knows."""
        if not tickers:
            return {}
        with self._ctx.lake() as lake:
            rows = lake.con.execute(
                "SELECT id, name, exchange FROM instruments WHERE id = ANY(?)",
                [list(dict.fromkeys(tickers))],
            ).fetchall()
        return {r[0]: (r[1], r[2]) for r in rows}

    @staticmethod
    def _paged[T](fetch: Callable[[int, int], Sequence[T]]) -> tuple[list[T], bool]:
        """The newest :data:`MAX_EXPORT_ROWS` rows, and whether more were left."""
        out: list[T] = []
        while len(out) <= MAX_EXPORT_ROWS:
            page = fetch(_PAGE, len(out))
            out.extend(page)
            if len(page) < _PAGE:
                break
        return out[:MAX_EXPORT_ROWS], len(out) > MAX_EXPORT_ROWS

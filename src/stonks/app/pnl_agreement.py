"""The nightly realised P&L agreement check (REQ-BOOKS-PNL-16).

For every active portfolio with trades, the realised P&L of the year so far
is read from the journal, from tax (before wash sales) and from the period
report. Journal and tax are compared to the cent per trade currency, and
all three in the portfolio's base currency (:mod:`stonks.insights.realised`).
A difference goes to the admins as one warning per portfolio and day.
Nothing changes: the check only reports. Shares only a holdings export
explains are left out of all three: nobody knows what they cost.

All three count Stonks' own fills, shares and options, and the trades a
broker sync or a CSV import brought (:mod:`stonks.connections.outside_trades`).
The tax side closes lots oldest first in every book, so a UK book's share
matching or a chosen lot method, which find another cost by law or by
choice, raise no false warning while its trades, fees, splits and rates are
still checked.

Shares only a holdings export explains were bought at an unknown cost. Tax
finds no gain on their sale, while the journal and the report count from the
export's price. Those sales are left out of every figure.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any

from stonks.app.context import AppContext
from stonks.app.period_report import PeriodReportService
from stonks.app.tax import TaxService
from stonks.connections.outside_trades import HOLDING_ID_BASE
from stonks.fx import load_fx_rates
from stonks.insights.realised import (
    Realised,
    RealisedAgreement,
    compare_realised,
    in_base,
    journal_realised,
    per_currency,
)
from stonks.journal.trips import JournalTrade, build_trades, load_ledger, openings_in_trade_currency
from stonks.logging import get_logger

_log = get_logger(__name__)

_BOOKS_SQL = (
    "SELECT p.id, upper(COALESCE(p.base_currency, 'USD')) AS base FROM portfolios p"
    " WHERE p.status = 'active' AND EXISTS ("
    "  SELECT 1 FROM fills f WHERE f.portfolio_id = p.id UNION ALL"
    "  SELECT 1 FROM broker_activities a WHERE a.portfolio_id = p.id AND a.kind = 'trade')"
    " ORDER BY p.id"
)


#: The figures compared with the journal in the base currency.
NAMES = {"tax": "tax", "report": "period report"}


@dataclass(frozen=True)
class BookAgreement:
    portfolio_id: str
    start: date
    end: date
    result: RealisedAgreement

    def detail(self) -> dict[str, Any]:
        return {
            "portfolio_id": self.portfolio_id,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "journal": self.result.journal,
            "tax": self.result.tax,
            "differences": self.result.differences,
            "base": self.result.base,
            "base_differences": self.result.base_differences,
        }


def _same_currency(amount: float, source: str, target: str, day: date) -> float | None:
    return amount if source == target else None


class PnlAgreementService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._tax = TaxService(context)
        self._reports = PeriodReportService(context)

    def check(self, portfolio_id: str, start: date, end: date, base: str = "USD") -> BookAgreement:
        """The realised P&L of ``portfolio_id`` closed in ``[start, end]``,
        from the journal, tax and the period report."""
        with self._ctx.state() as state:
            ledger = load_ledger(state, portfolio_id)
        currencies = self._tax.trade_currencies(sorted({f.ticker for f in ledger.fills}))
        wanted = {*currencies.values(), *(f.currency for f in ledger.fills if f.currency)}
        fx = None
        if wanted - {base}:
            with self._ctx.lake() as lake:
                fx = load_fx_rates(lake, {*wanted, base}, end=end)
        convert = fx.convert if fx is not None else _same_currency
        now = datetime.combine(end, time.max, UTC)
        trades = build_trades(openings_in_trade_currency(ledger, fx), bars=None, now=now)

        def closed(legs: list[JournalTrade]) -> list[Realised]:
            return journal_realised(legs, start, end, currencies, default_currency=base)

        journal = closed([t for t in trades if t.trade_id < HOLDING_ID_BASE])
        # what the report counts on shares whose cost is unknown
        unknown = in_base(
            closed([t for t in trades if t.trade_id >= HOLDING_ID_BASE]), base, convert
        )
        report = self._reports.realised(portfolio_id, start, end)
        tax = self._tax.realised_before_wash(portfolio_id, start, end)
        figures = {
            "journal": in_base(journal, base, convert),
            "tax": in_base(tax, base, convert),
            "report": None if report is None or unknown is None else report - unknown,
        }
        result = compare_realised(per_currency(journal), per_currency(tax), figures)
        return BookAgreement(portfolio_id, start, end, result)

    def check_all(self, today: date) -> list[BookAgreement]:
        """Every active portfolio with trades, from 1 January to ``today``.
        A book whose check raises is logged and skipped, never the run."""
        with self._ctx.state() as state:
            books = state.sql(_BOOKS_SQL)
        out: list[BookAgreement] = []
        for row in books:
            try:
                out.append(self.check(row["id"], date(today.year, 1, 1), today, row["base"]))
            except Exception as exc:  # one book never stops the others
                _log.warning("pnl_agreement.book_failed", portfolio_id=row["id"], error=str(exc))
        return out


def report_differences(
    results: list[BookAgreement],
    today: date,
    publish: Callable[[Any], Any],
) -> list[str]:
    """Tell the admins about each book whose figures differ, once per day.
    The portfolio ids alerted on. Never raises on a failed send."""
    from stonks.notify.events import Audience, Event

    differing = [r for r in results if not r.result.agrees]
    if not differing:
        return []
    sent: list[str] = []
    for item in differing:
        gaps = [f"{ccy} {diff:+.2f}" for ccy, diff in item.result.differences.items()]
        gaps += [
            f"{NAMES[other]} {diff:+.2f} in the base currency"
            for other, diff in item.result.base_differences.items()
        ]
        event = Event(
            category="system",
            level="warning",
            title="Realised P&L does not agree",
            body=(
                f"Portfolio {item.portfolio_id}: the journal, the tax lots and the period report "
                f"differ on realised P&L from {item.start} to {item.end} ({', '.join(gaps)}, "
                "journal less the other). Nothing was changed. Check the trades of that book."
            ),
            audience=Audience.admins(),
            dedupe_key=f"pnl_agreement:{item.portfolio_id}:{today}",
            portfolio_id=item.portfolio_id,
        )
        try:
            publish(event)
        except Exception as exc:
            _log.error("pnl_agreement.alert_failed", portfolio_id=item.portfolio_id, error=str(exc))
            continue
        sent.append(item.portfolio_id)
    return sent

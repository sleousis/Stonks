"""The nightly realised P&L agreement check (REQ-BOOKS-PNL-16).

For every active portfolio with fills, the realised P&L of the year so far
is read from the journal and from tax (before wash sales) and compared to
the cent per trade currency (:mod:`stonks.insights.realised`). A difference
goes to the admins as one warning per portfolio and day. Nothing changes:
the check only reports.

Both sides count Stonks' own fills, shares and options. The journal also reads trades a
broker sync or a CSV import brought (REQ-BOOKS-JRN-14) while tax reads the
imported ones only, so counting them would report a difference every night.
A UK book is left out: share matching finds another cost than lots by law.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from typing import Any

from stonks.app.context import AppContext
from stonks.app.tax import TaxService
from stonks.insights.realised import RealisedAgreement, compare_realised, journal_realised
from stonks.journal.trips import build_trades, load_ledger
from stonks.logging import get_logger

_log = get_logger(__name__)

_BOOKS_SQL = (
    "SELECT p.id, upper(COALESCE(p.base_currency, 'USD')) AS base FROM portfolios p"
    " WHERE p.status = 'active' AND EXISTS ("
    "  SELECT 1 FROM fills f WHERE f.portfolio_id = p.id) ORDER BY p.id"
)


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
        }


class PnlAgreementService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._tax = TaxService(context)

    def check(self, portfolio_id: str, start: date, end: date, base: str = "USD") -> BookAgreement:
        """Journal and tax realised P&L of ``portfolio_id`` closed in ``[start, end]``."""
        with self._ctx.state() as state:
            ledger = load_ledger(state, portfolio_id)
        own = tuple(f for f in ledger.fills if f.source == "stonks")
        ledger = replace(ledger, fills=own)
        now = datetime.combine(end, time.max, UTC)
        trades = build_trades(ledger, bars=None, now=now)
        currencies = self._tax.trade_currencies(sorted({t.ticker for t in trades}))
        journal = journal_realised(trades, start, end, currencies, default_currency=base)
        tax = self._tax.realised_before_wash(portfolio_id, start, end)
        return BookAgreement(portfolio_id, start, end, compare_realised(journal, tax))

    def check_all(self, today: date) -> list[BookAgreement]:
        """Every active portfolio with fills, from 1 January to ``today``.
        A UK book is left out (see above).
        A book whose check raises is logged and skipped, never the run."""
        with self._ctx.state() as state:
            books = state.sql(_BOOKS_SQL)
        out: list[BookAgreement] = []
        for row in books:
            try:
                if not self._tax.closes_lots(row["id"]):
                    continue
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
        gaps = ", ".join(f"{ccy} {diff:+.2f}" for ccy, diff in item.result.differences.items())
        event = Event(
            category="system",
            level="warning",
            title="Realised P&L does not agree",
            body=(
                f"Portfolio {item.portfolio_id}: the journal and the tax lots differ on realised "
                f"P&L from {item.start} to {item.end} ({gaps}, journal less tax). Nothing was "
                "changed. Check the trades of that book."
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

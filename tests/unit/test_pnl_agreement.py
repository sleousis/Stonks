"""P&L figures agree and never mix kinds (REQ-BOOKS-PNL-8, -14, -15, -16).

- An MWR over less than a year is a plain cumulative rate, never annualized.
- One snapshot is not a history: every return reads "not enough history".
- A missing day is never filled in: the period return spans the gap.
- Realised P&L from the journal and from tax (before wash sales) agree to
  the cent for the same book and dates.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.backtest.corporate_actions import CorporateActionRecord
from stonks.insights.pnl import period_pnl
from stonks.insights.realised import (
    Realised,
    RealisedAgreement,
    compare_realised,
    in_base,
    journal_realised,
    per_currency,
    tax_realised,
)
from stonks.insights.returns import Flow, mwr, mwr_is_annualized
from stonks.journal.trips import Ledger, LedgerFill, build_trades
from stonks.tax.lots import TaxFill, TaxSettings, TaxSplit, realized_disposals

# ---- REQ-BOOKS-PNL-8 ---------------------------------------------------------


def test_mwr_under_a_year_is_the_plain_cumulative_rate():
    # +10% over half a year is +10%, not about +21% per year
    points = [(date(2026, 1, 1), 100.0), (date(2026, 7, 1), 110.0)]
    assert mwr(points, []) == pytest.approx(0.10, rel=1e-9)
    assert mwr_is_annualized(points) is False


def test_mwr_under_a_year_weighs_a_deposit_but_stays_cumulative():
    points = [(date(2026, 1, 1), 100.0), (date(2026, 4, 1), 200.0), (date(2026, 7, 1), 220.0)]
    out = mwr(points, [Flow(date(2026, 4, 1), 100.0)])
    assert out is not None
    # money-weighted over the range: between the two sub-period returns, not annualized
    assert 0.0 < out < 0.15


def test_mwr_over_a_year_is_annualized():
    points = [(date(2024, 1, 1), 100.0), (date(2026, 1, 1), 121.0)]
    assert mwr(points, []) == pytest.approx(1.21 ** (365 / 731) - 1)  # 731 days, a leap year
    assert mwr_is_annualized(points) is True
    assert mwr_is_annualized([(date(2026, 1, 1), 1.0), (date(2026, 12, 31), 1.0)]) is False
    assert mwr_is_annualized([(date(2025, 1, 1), 1.0), (date(2026, 1, 1), 1.0)]) is True
    assert mwr_is_annualized([]) is None


# ---- REQ-BOOKS-PNL-14 --------------------------------------------------------


def test_one_snapshot_gives_no_return_at_all_not_zero():
    rows = period_pnl([(date(2026, 3, 2), 10_000.0)])
    assert rows, "the periods are still listed"
    for row in rows:
        assert row.change is None and row.change_pct is None and row.twr is None, row.period


# ---- REQ-BOOKS-PNL-15 --------------------------------------------------------


def test_a_missing_day_is_not_filled_and_the_period_return_spans_it():
    # Tue and Wed missing (tick skipped): no value is made up for them
    points = [
        (date(2026, 3, 2), 100.0),
        (date(2026, 3, 3), 110.0),
        (date(2026, 3, 9), 121.0),
    ]
    rows = {r.period: r for r in period_pnl(points, max_gap_days=4)}
    assert rows["1d"].change is None  # six days is not a day
    assert rows["1w"].start_day == date(2026, 3, 2)
    assert rows["1w"].twr == pytest.approx(0.21)
    assert rows["inception"].change == pytest.approx(21.0)


# ---- REQ-BOOKS-PNL-16 --------------------------------------------------------


def _ts(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T15:30:00+00:00")


_FILLS = [
    # id, side, qty, price, fee, day
    (1, "buy", 10.0, 100.00, 1.00, "2026-01-05"),
    (2, "buy", 5.0, 110.00, 1.00, "2026-01-12"),
    (3, "sell", 12.0, 120.00, 1.50, "2026-02-02"),  # closes 10 + 2, both lots
    (4, "sell", 4.0, 70.00, 0.75, "2026-03-10"),  # after the 2:1 split: 3 left x 2 = 6
    (5, "sell", 3.0, 50.00, 0.33, "2026-04-14"),  # shorts 1 past the long lots
    (6, "buy", 1.0, 45.00, 0.10, "2026-04-20"),  # covers the short
]
_SPLIT = date(2026, 3, 2)


def _ledger() -> Ledger:
    fills = tuple(
        LedgerFill(
            fill_id=i,
            client_id=f"c{i}",
            ticker="ACME.US",
            side=side,  # type: ignore[arg-type]
            quantity=qty,
            price=price,
            fee=fee,
            filled_at=_ts(day),
            strategy_id="s1",
            origin="strategy",
        )
        for i, side, qty, price, fee, day in _FILLS
    )
    split = CorporateActionRecord(
        timestamp=datetime.combine(_SPLIT, datetime.min.time(), UTC),
        ticker="ACME.US",
        kind="split",
        value=2.0,
        quantity_before=3.0,
        quantity_after=6.0,
        cash_delta=0.0,
    )
    dividend = CorporateActionRecord(
        timestamp=datetime(2026, 3, 5, tzinfo=UTC),
        ticker="ACME.US",
        kind="dividend",
        value=0.5,
        quantity_before=6.0,
        quantity_after=6.0,
        cash_delta=3.0,
    )
    return Ledger(fills=fills, orders={}, corporate_actions=(split, dividend))


def _tax_fills() -> list[TaxFill]:
    return [
        TaxFill(
            id=i,
            ticker="ACME.US",
            side=side,  # type: ignore[arg-type]
            quantity=qty,
            price=price,
            fee=fee,
            filled_at=_ts(day),
            currency="USD",
        )
        for i, side, qty, price, fee, day in _FILLS
    ]


def test_journal_and_tax_realised_agree_to_the_cent():
    trades = build_trades(_ledger(), bars=None, now=datetime(2026, 5, 1, tzinfo=UTC))
    disposals = realized_disposals(
        _tax_fills(),
        TaxSettings(wash_sales=False),
        splits=[TaxSplit(ticker="ACME.US", ex_date=_SPLIT, ratio=2.0)],
    )
    for start, end in [
        (date(2026, 1, 1), date(2026, 12, 31)),
        (date(2026, 2, 1), date(2026, 2, 28)),
        (date(2026, 3, 1), date(2026, 3, 31)),
        (date(2026, 4, 1), date(2026, 4, 30)),
    ]:
        journal = per_currency(journal_realised(trades, start, end))
        tax = per_currency(tax_realised(disposals, start, end))
        assert journal and journal == tax, (start, journal, tax)
        check = compare_realised(journal, tax)
        assert check.agrees and check.differences == {}


def test_journal_realised_leaves_dividends_out():
    trades = build_trades(_ledger(), bars=None, now=datetime(2026, 5, 1, tzinfo=UTC))
    march = per_currency(journal_realised(trades, date(2026, 3, 1), date(2026, 3, 31)))
    # 4 of fill 2's 6 post-split shares (55 each, 0.40 of its fee) sold at 70;
    # the 3.00 dividend of 5 March is not realised trading P&L
    assert march == {"USD": pytest.approx(round(4 * 70.0 - 0.75 - (4 * 55.0 + 0.40), 2))}


def test_a_difference_of_a_cent_is_reported():
    check = compare_realised({"USD": 10.00}, {"USD": 10.01, "EUR": 5.0})
    assert isinstance(check, RealisedAgreement)
    assert not check.agrees
    assert check.differences == {"USD": pytest.approx(-0.01), "EUR": pytest.approx(-5.0)}


def test_the_base_currency_figures_are_compared_too():
    """The report is compared in the base currency. A figure with no rate is
    left out, never read as zero."""
    same = {"USD": 10.0}
    ok = compare_realised(same, same, {"journal": 8.0, "tax": 8.004, "report": None})
    assert ok.agrees and ok.base == {"journal": 8.0, "tax": 8.0}
    off = compare_realised(same, same, {"journal": 8.0, "tax": 8.0, "report": 7.5})
    assert not off.agrees and off.base_differences == {"report": pytest.approx(0.5)}


def test_a_sum_with_a_missing_rate_is_no_figure():
    rows = [
        Realised(date(2026, 3, 2), "EUR", 10.0),
        Realised(date(2026, 3, 3), "USD", 10.0),
    ]
    assert in_base(rows, "EUR", lambda a, s, t, d: a if s == t else a * 0.8) == pytest.approx(18.0)
    assert in_base(rows, "EUR", lambda a, s, t, d: a if s == t else None) is None


# ---- REQ-PORT-PNL-16 ---------------------------------------------------------


def test_a_split_never_shows_as_a_gain_or_loss():
    """The tick scales held shares on the ex-date, so the book's value and
    its daily P&L do not move on a split. Cost per share halves in tax and
    the journal (checked above), and the dividend is income on the new count."""
    from stonks.core.corporate_actions import CorporateActions, Dividend, Split
    from stonks.core.types import Portfolio
    from stonks.production.corporate_actions import apply_corporate_actions
    from stonks.production.pnl import daily_pnl

    book = Portfolio(cash=500.0, positions={"X": 10.0})
    before = book.cash + 10.0 * 100.0  # close before the split
    actions = CorporateActions.from_events(
        [Split("X", date(2026, 3, 18), 2.0), Dividend("X", date(2026, 3, 25), 0.5)]
    )
    apply_corporate_actions(book, actions, since=date(2026, 3, 17), as_of=date(2026, 3, 18))
    assert book.positions == {"X": 20.0}
    after = book.cash + book.positions["X"] * 50.0  # raw close halves on the ex-date
    rows = daily_pnl([(date(2026, 3, 17), before), (date(2026, 3, 18), after)])
    assert rows[-1].daily_change == pytest.approx(0.0)

    apply_corporate_actions(book, actions, since=date(2026, 3, 18), as_of=date(2026, 3, 25))
    assert book.cash == pytest.approx(500.0 + 20 * 0.5)  # on the post-split count

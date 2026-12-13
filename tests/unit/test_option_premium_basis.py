"""Option premiums in the cost of the shares an assignment or an exercise
delivers: tax lots, average cost and the journal (REQ-ADV-OPTLIVE-19).

The same four cases run through all three. Each opens one contract at 2.00
(200 of premium) with a fee of 1, then settles it at a strike of 100."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.app.cost_basis import FillLot, average_costs
from stonks.journal.analytics import group_stats, pnl_calendar
from stonks.journal.trips import Ledger, LedgerFill, LedgerOrder, build_trades
from stonks.tax.lots import TaxFill, TaxSettings, open_lots, realized_disposals

CALL = "X.US:2026-03-20:C:100"
PUT = "X.US:2026-03-20:P:100"
NO_WASH = TaxSettings(wash_sales=False)


def at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(hour=21, tzinfo=UTC)


#: option, side it was opened on, the stock's side at the strike, and the
#: price each share really changed hands at.
CASES = [
    pytest.param(CALL, "buy", "buy", 102.01, id="long call exercised"),
    pytest.param(PUT, "sell", "buy", 98.01, id="short put assigned"),
    pytest.param(PUT, "buy", "sell", 97.99, id="long put exercised"),
    pytest.param(CALL, "sell", "sell", 101.99, id="short call assigned"),
]


def tax_fill(i, ticker, side, qty, price, day, fee=0.0, settles=None):
    return TaxFill(i, ticker, side, qty, price, fee, at(day), "USD", settles_into=settles)


def settled(option: str, opened: str, stock: str) -> list[TaxFill]:
    """The option opened and settled into 100 shares (fill 3 into fill 4)."""
    closed = "sell" if opened == "buy" else "buy"
    return [
        tax_fill(2, option, opened, 1, 200.0, "2026-02-02", fee=1.0),
        tax_fill(3, option, closed, 1, 0.0, "2026-03-20", settles=4),
        tax_fill(4, "X.US", stock, 100, 100.0, "2026-03-20"),
    ]


@pytest.mark.parametrize(("option", "opened", "stock", "per_share"), CASES)
def test_tax_lots_move_the_premium_into_the_shares(option, opened, stock, per_share):
    fills = settled(option, opened, stock)
    if stock == "sell":
        fills.insert(0, tax_fill(1, "X.US", "buy", 100, 90.0, "2026-01-05"))
    disposals = realized_disposals(fills, NO_WASH)
    assert all(d.ticker == "X.US" for d in disposals)  # the option is no gain of its own
    if stock == "buy":
        assert disposals == []
        [lot] = open_lots(fills, at("2026-03-20").date(), NO_WASH)
        assert (lot.ticker, lot.quantity) == ("X.US", 100)
        assert lot.cost_basis == pytest.approx(per_share * 100)
        assert lot.acquired == at("2026-03-20").date()
    else:
        [sale] = disposals
        assert sale.proceeds == pytest.approx(per_share * 100)
        assert sale.gain == pytest.approx((per_share - 90.0) * 100)
        assert open_lots(fills, at("2026-03-20").date(), NO_WASH) == []


def test_an_expired_option_is_still_a_gain_of_its_own():
    fills = [
        tax_fill(1, PUT, "sell", 1, 200.0, "2026-02-02", fee=1.0),
        tax_fill(2, PUT, "buy", 1, 0.0, "2026-03-20"),
    ]
    [d] = realized_disposals(fills, NO_WASH)
    assert (d.ticker, d.gain) == (PUT, pytest.approx(199.0))


def test_an_exercised_option_is_no_wash_sale_and_part_stays_open():
    """Exercising one of two calls realises no loss, so nothing is
    disallowed, and the other contract keeps its own cost."""
    fills = [
        tax_fill(1, CALL, "buy", 2, 200.0, "2026-03-02"),
        tax_fill(2, CALL, "sell", 1, 0.0, "2026-03-20", settles=3),
        tax_fill(3, "X.US", "buy", 100, 100.0, "2026-03-20"),
    ]
    assert realized_disposals(fills, TaxSettings()) == []
    lots = {x.ticker: x for x in open_lots(fills, at("2026-03-20").date(), TaxSettings())}
    assert lots[CALL].quantity == 1 and lots[CALL].cost_basis == pytest.approx(200.0)
    assert lots["X.US"].cost_basis == pytest.approx(10_200.0)


UK = TaxSettings(jurisdiction="uk")


@pytest.mark.parametrize(("option", "opened", "stock", "per_share"), CASES)
def test_uk_share_matching_moves_the_premium_too(option, opened, stock, per_share):
    fills = settled(option, opened, stock)
    if stock == "sell":
        fills.insert(0, tax_fill(1, "X.US", "buy", 100, 90.0, "2026-01-05"))
    disposals = realized_disposals(fills, UK)
    held = open_lots(fills, at("2026-03-20").date(), UK)
    if stock == "buy":
        assert disposals == []
        [pool] = held
        assert (pool.ticker, pool.cost_basis) == ("X.US", pytest.approx(per_share * 100))
    else:
        [sale] = disposals
        assert (sale.ticker, sale.matching) == ("X.US", "section_104")
        assert sale.gain == pytest.approx((per_share - 90.0) * 100)
        assert held == []


def test_uk_an_expired_contract_stays_a_gain_when_another_was_assigned_that_day():
    """Two puts sold at 200 each: one expires, one is assigned the same day.
    Only the assigned one's premium moves into the shares."""
    fills = [
        tax_fill(1, PUT, "sell", 2, 200.0, "2026-02-02"),
        tax_fill(2, PUT, "buy", 1, 0.0, "2026-03-20"),
        tax_fill(3, PUT, "buy", 1, 0.0, "2026-03-20", settles=4),
        tax_fill(4, "X.US", "buy", 100, 100.0, "2026-03-20"),
    ]
    [d] = realized_disposals(fills, UK)
    assert (d.ticker, d.gain) == (PUT, pytest.approx(200.0))
    [pool] = open_lots(fills, at("2026-03-20").date(), UK)
    assert pool.cost_basis == pytest.approx(9800.0)


def test_uk_an_option_the_book_never_opened_leaves_nothing_behind():
    for side in ("buy", "sell"):
        fills = [
            tax_fill(1, PUT, side, 1, 0.0, "2026-03-20", settles=2),
            tax_fill(2, "X.US", "buy", 100, 100.0, "2026-03-20"),
        ]
        assert realized_disposals(fills, UK) == []
        [pool] = open_lots(fills, at("2026-03-20").date(), UK)
        assert (pool.ticker, pool.cost_basis) == ("X.US", pytest.approx(10000.0))


def test_an_option_the_book_never_opened_carries_no_premium_and_no_phantom_lot():
    fills = [
        tax_fill(1, PUT, "buy", 1, 0.0, "2026-03-20", settles=2),
        tax_fill(2, "X.US", "buy", 100, 100.0, "2026-03-20"),
    ]
    [lot] = open_lots(fills, at("2026-03-20").date(), NO_WASH)
    assert (lot.ticker, lot.cost_basis) == ("X.US", pytest.approx(10_000.0))


# ---- average cost ------------------------------------------------------------------


def lot(i, ticker, qty, price, fee=0.0, settles=None):
    return FillLot(
        ticker,
        qty,
        price,
        fee=fee,
        multiplier=100.0 if ":" in ticker else 1.0,
        fill_id=i,
        settles_into=settles,
    )


@pytest.mark.parametrize(("option", "opened", "stock", "per_share"), CASES)
def test_the_average_cost_counts_the_premium(option, opened, stock, per_share):
    sign = 1 if opened == "buy" else -1
    shares = 100 if stock == "buy" else -100
    costs = average_costs(
        [
            lot(1, option, sign, 2.0, fee=1.0),
            lot(2, option, -sign, 0.0, settles=3),
            lot(3, "X.US", shares, 100.0),
        ]
    )
    assert costs == {"X.US": pytest.approx(per_share)}


def test_an_option_fee_counts_per_unit_of_the_contract():
    assert average_costs([lot(1, CALL, 1, 2.0, fee=1.0)])[CALL] == pytest.approx(2.01)


# ---- the journal ---------------------------------------------------------------------


def row(i, ticker, side, qty, price, day, fee=0.0):
    return LedgerFill(i, f"o{i}", ticker, side, qty, price, fee, at(day), None, origin="manual")


def ledger(option, opened, stock, *, event="assignment") -> Ledger:
    closed = "sell" if opened == "buy" else "buy"
    fills = [
        row(2, option, opened, 1, 2.0, "2026-02-02", fee=1.0),
        row(3, option, closed, 1, 0.0, "2026-03-20"),
        row(4, "X.US", stock, 100, 100.0, "2026-03-20"),
    ]
    order = LedgerOrder(
        "o3", option, closed, "market", None, False, {"option_event": event}, at("2026-03-20")
    )
    return Ledger(tuple(fills), {"o3": order}, settlements={3: 4})


@pytest.mark.parametrize(("option", "opened", "stock", "per_share"), CASES)
def test_the_journal_moves_the_premium_into_the_shares(option, opened, stock, per_share):
    trades = {
        t.ticker: t
        for t in build_trades(
            ledger(option, opened, stock), bars=None, now=at("2026-04-01"), marks={"X.US": 110.0}
        )
    }
    leg = trades[option]
    assert leg.exit_trigger == "assignment" and not leg.is_open
    assert (leg.entry_price, leg.multiplier, leg.pnl) == (2.0, 100.0, 0.0)
    assert leg.premium_to_shares == pytest.approx(199.0 if opened == "sell" else -201.0)
    assert not leg.is_result
    shares = trades["X.US"]
    assert shares.is_open and shares.entry_price == pytest.approx(per_share)
    sign = 1 if stock == "buy" else -1
    assert shares.pnl == pytest.approx(sign * (110.0 - per_share) * 100)


def test_an_option_that_became_shares_is_neither_a_win_nor_a_loss():
    trades = build_trades(ledger(PUT, "sell", "buy"), bars=None, now=at("2026-04-01"))
    [stats] = group_stats(trades, lambda t: ["all"])
    assert (stats.trades, stats.open, stats.losses) == (0, 1, 0)
    assert pnl_calendar(trades, lambda t: t.pnl).trades == 0


def test_a_closed_option_counts_its_multiplier_and_an_open_one_takes_its_mark():
    fills = (
        row(1, CALL, "buy", 1, 2.0, "2026-02-02", fee=1.0),
        row(2, CALL, "sell", 1, 3.5, "2026-02-10", fee=1.0),
        row(3, PUT, "sell", 2, 4.0, "2026-02-10"),
    )
    day = at("2026-02-27").date()
    trades = {
        t.ticker: t
        for t in build_trades(
            Ledger(fills), bars=None, now=at("2026-03-01"), marks={PUT: 1.5}, mark_days={PUT: day}
        )
    }
    assert trades[CALL].pnl == pytest.approx(148.0) and trades[CALL].exit_price == 3.5
    assert trades[CALL].is_result
    short = trades[PUT]
    assert (short.side, short.exit_price, short.mark_date) == ("short", 1.5, day)
    assert short.pnl == pytest.approx(500.0)


def test_an_unopened_option_that_settles_leaves_no_journal_trade():
    book = Ledger(
        (
            row(3, PUT, "buy", 1, 0.0, "2026-03-20"),
            row(4, "X.US", "buy", 100, 100.0, "2026-03-20"),
        ),
        settlements={3: 4},
    )
    [trade] = build_trades(book, bars=None, now=at("2026-04-01"))
    assert (trade.ticker, trade.entry_price) == ("X.US", 100.0)

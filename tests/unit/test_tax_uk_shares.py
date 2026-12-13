"""UK share matching (REQ-BOOKS-TAX-21), on HMRC's own worked examples:
CG51560 and CG51590 in the Capital Gains Manual, and helpsheet HS284."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.fx import FxRates
from stonks.tax import (
    TaxFill,
    TaxSettings,
    TaxSplit,
    gains_rows,
    open_lot_rows,
    open_lots,
    realized_disposals,
)
from stonks.tax.preview import preview_trade, year_tax
from stonks.tax.settings import TaxRatesConfig

UK = TaxSettings(jurisdiction="uk")


def fill(i, side, qty, total, day, *, fee=0.0, ccy="GBP", hour=12):
    """A fill worth ``total`` in all, as the manual states its examples."""
    return TaxFill(
        id=i,
        ticker="X.LSE",
        side=side,
        quantity=qty,
        price=total / qty,
        fee=fee,
        filled_at=datetime.fromisoformat(day).replace(hour=hour, tzinfo=UTC),
        currency=ccy,
    )


def test_cg51590_example_1_ms_davy():
    fills = [
        fill(1, "buy", 1000, 1300, "2006-04-15"),
        fill(2, "buy", 1000, 1450, "2006-08-04"),
        fill(3, "buy", 500, 950, "2007-01-19"),
        fill(4, "sell", 2000, 6850, "2010-03-16"),
        fill(5, "buy", 2000, 6790, "2010-04-07"),
        fill(6, "sell", 2200, 7700, "2010-12-10"),
    ]
    first, second = realized_disposals(fills, UK)
    assert (first.matching, first.acquired) == ("thirty_days", date(2010, 4, 7))
    assert first.gain == pytest.approx(60)
    assert second.matching == "section_104"
    assert second.cost_basis == pytest.approx(3256)
    assert second.gain == pytest.approx(4444)
    (pool,) = open_lots(fills, date(2010, 12, 31), UK)
    assert pool.quantity == pytest.approx(300)
    assert pool.cost_basis == pytest.approx(444)


def test_cg51590_example_2_mr_browne():
    fills = [
        fill(1, "buy", 10_000, 2500, "2008-08-17"),
        fill(2, "buy", 10_000, 2600, "2009-04-01"),
        fill(3, "buy", 4_000, 1060, "2009-10-08"),  # the rights issue
        fill(4, "sell", 7_500, 3000, "2012-12-10"),
    ]
    (d,) = realized_disposals(fills, UK)
    assert d.cost_basis == pytest.approx(1925)
    assert d.gain == pytest.approx(1075)
    assert sum(p.amount for p in d.cost_parts) == pytest.approx(d.cost_basis)


def test_hs284_example_mr_schneider():
    fills = [
        fill(1, "buy", 9_500, 9_500, "2020-01-06"),
        fill(2, "sell", 4_000, 6_000, "2023-08-30"),
        fill(3, "buy", 500, 850, "2023-09-11"),
    ]
    bnb, pool = realized_disposals(fills, UK)
    assert (bnb.matching, bnb.quantity) == ("thirty_days", 500)
    assert bnb.proceeds == pytest.approx(750)
    assert bnb.gain == pytest.approx(-100)
    assert (pool.matching, pool.quantity) == ("section_104", 3_500)


@pytest.mark.parametrize(
    ("held", "sold", "sold_on", "bought", "bought_on", "matches", "left"),
    [
        # Miss A: the 30th day still counts
        (1000, 1000, "2011-07-01", 1000, "2011-07-31", [("thirty_days", 1000)], 1000),
        # Mr B: part 30 days, part pool
        (
            2500, 1700, "2012-03-27", 500, "2012-03-30",
            [("thirty_days", 500), ("section_104", 1200)], 1300,
        ),
        # Mrs C: the 31st day does not
        (10_000, 2000, "2009-02-28", 3000, "2009-03-31", [("section_104", 2000)], 11_000),
    ],
)  # fmt: skip
def test_cg51560_examples(held, sold, sold_on, bought, bought_on, matches, left):
    fills = [
        fill(1, "buy", held, held, "2005-01-10"),
        fill(2, "sell", sold, sold * 2, sold_on),
        fill(3, "buy", bought, bought * 3, bought_on),
    ]
    got = realized_disposals(fills, UK)
    assert [(d.matching, d.quantity) for d in got] == matches
    (pool,) = open_lots(fills, date(2013, 1, 1), UK)
    assert pool.quantity == pytest.approx(left)


def test_a_days_trades_are_one_sale_and_one_buy_and_the_same_day_comes_first():
    fills = [
        fill(1, "buy", 100, 100, "2024-01-02"),
        fill(2, "sell", 10, 20, "2024-05-01", hour=9),
        fill(3, "buy", 10, 30, "2024-05-01", hour=10, fee=2),
        fill(4, "sell", 10, 40, "2024-05-01", hour=11, fee=1),
        fill(5, "buy", 4, 12, "2024-05-20"),
    ]
    same, later, pool = realized_disposals(fills, UK)
    assert [(d.matching, d.quantity) for d in (same, later, pool)] == [
        ("same_day", 10),
        ("thirty_days", 4),
        ("section_104", 6),
    ]
    # both sales at their average, net of fees
    assert same.proceeds == pytest.approx(10 * 59 / 20)
    assert same.cost_basis == pytest.approx(32)
    assert pool.cost_basis == pytest.approx(6)


def test_a_same_day_match_wins_over_an_earlier_sales_thirty_days():
    fills = [
        fill(1, "buy", 10, 10, "2024-01-02"),
        fill(2, "sell", 5, 10, "2024-05-01"),
        fill(3, "sell", 5, 10, "2024-05-10", hour=9),
        fill(4, "buy", 5, 15, "2024-05-10"),
    ]
    got = realized_disposals(fills, UK)
    assert [(d.disposed.day, d.matching) for d in got] == [(1, "section_104"), (10, "same_day")]


def test_a_split_between_the_sale_and_the_buy_back_rescales_the_match():
    fills = [
        fill(1, "buy", 100, 1000, "2024-01-02"),
        fill(2, "sell", 10, 200, "2024-05-01"),
        fill(3, "buy", 20, 180, "2024-05-20"),
    ]
    splits = [TaxSplit("X.LSE", date(2024, 5, 10), 2.0)]
    (d,) = realized_disposals(fills, UK, None, splits)
    assert (d.matching, d.quantity) == ("thirty_days", 10)
    assert d.gain == pytest.approx(20)
    (pool,) = open_lots(fills, date(2024, 12, 31), UK, None, splits)
    assert (pool.quantity, pool.cost_basis) == (200, pytest.approx(1000))
    (before,) = open_lots(fills, date(2024, 5, 9), UK, None, splits)
    assert before.quantity == 90  # the split had not come yet


def test_a_short_sale_is_matched_by_the_next_later_buy():
    fills = [
        fill(1, "sell", 10, 100, "2024-01-02"),
        fill(2, "buy", 15, 120, "2024-06-03"),
    ]
    (short,) = open_lots(fills, date(2024, 2, 1), UK)
    assert (short.kind, short.quantity, short.cost_basis) == ("short", 10, 100)
    (d,) = realized_disposals(fills, UK)
    assert (d.matching, d.disposed) == ("later_buy", date(2024, 1, 2))
    assert d.gain == pytest.approx(20)
    (pool,) = open_lots(fills, date(2024, 12, 31), UK)
    assert (pool.kind, pool.quantity) == ("long", 5)


def test_the_pool_converts_each_purchase_at_its_own_days_rate():
    fx = FxRates(
        [
            ("USD", "GBP", date(2024, 1, 2), 0.5),
            ("USD", "GBP", date(2024, 2, 1), 0.8),
            ("USD", "GBP", date(2024, 6, 3), 1.0),
        ]
    )
    fills = [
        fill(1, "buy", 10, 100, "2024-01-02", ccy="USD"),
        fill(2, "buy", 10, 100, "2024-02-01", ccy="USD"),
        fill(3, "sell", 10, 200, "2024-06-03", ccy="USD"),
    ]
    (row,) = gains_rows(realized_disposals(fills, UK), 2024, "GBP", fx)
    assert (row["cost_basis"], row["cost_basis_base"]) == ("100.00", "65.00")
    assert row["gain_base"] == "135.00"
    # a pool has no one purchase day and no holding period
    assert (row["acquired"], row["holding_period"], row["open_fill_id"]) == ("", "", "")
    assert row["matching"] == "section_104"
    held = open_lots(fills, date(2024, 6, 30), UK)
    (lot,) = open_lot_rows(held, date(2024, 6, 30), "GBP", fx)
    assert (lot["cost_basis_base"], lot["acquired"], lot["days_held"]) == ("65.00", "", "")


def test_a_cost_in_two_currencies_shows_only_in_the_base_currency():
    fx = FxRates([("USD", "GBP", date(2024, 1, 2), 0.5)])
    fills = [
        fill(1, "buy", 10, 100, "2024-01-02", ccy="USD"),
        fill(2, "buy", 10, 100, "2024-02-01", ccy="GBP"),
        fill(3, "sell", 10, 200, "2024-06-03", ccy="GBP"),
    ]
    (row,) = gains_rows(realized_disposals(fills, UK), 2024, "GBP", fx)
    assert (row["cost_basis"], row["gain"]) == ("", "")
    assert (row["cost_basis_base"], row["gain_base"]) == ("75.00", "125.00")


def test_the_preview_shows_the_trades_part_of_the_days_sale():
    fills = [
        fill(1, "buy", 100, 100, "2024-01-02"),
        fill(2, "sell", 10, 40, "2024-05-01", hour=9),
    ]
    got = preview_trade(
        fills, UK, TaxRatesConfig(), ticker="X.LSE", side="sell", quantity=10, price=2,
        when=datetime(2024, 5, 1, 15, tzinfo=UTC), currency="GBP",
    )  # fmt: skip
    (lot,) = got.lots
    assert (lot.matching, lot.quantity) == ("section_104", pytest.approx(10))
    assert lot.gain == pytest.approx(20)  # half of 60 proceeds less 20 cost
    year = year_tax(fills, UK, TaxRatesConfig(), year=2024)
    assert got.year_tax_change == pytest.approx(0.24 * (40 - 30))
    assert year.estimated_tax == pytest.approx(0.24 * 30)


def test_other_jurisdictions_still_close_lots():
    fills = [
        fill(1, "buy", 10, 100, "2024-01-02"),
        fill(2, "buy", 10, 200, "2024-02-01"),
        fill(3, "sell", 10, 300, "2024-06-03"),
    ]
    (eu,) = realized_disposals(fills, TaxSettings(jurisdiction="eu"))
    (uk,) = realized_disposals(fills, UK)
    assert (eu.matching, eu.cost_basis) == ("lot", 100)
    assert uk.cost_basis == pytest.approx(150)

"""Shares of unknown cost (review finding 30): an opening holding from a
holdings export is held, so selling it closes a lot instead of opening a
short, but its cost and gain stay empty and leave every estimate."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.fx import FxRates
from stonks.tax.export import COST_UNKNOWN, GAINS_COLUMNS, gains_rows, open_lot_rows
from stonks.tax.lots import TaxFill, TaxSettings, open_lots, realized_disposals
from stonks.tax.pack import PackFile, build_pack
from stonks.tax.preview import preview_trade, year_tax
from stonks.tax.settings import TaxRatesConfig

US = TaxSettings()
UK = TaxSettings(jurisdiction="uk")


def fill(i: int, side: str, qty: float, price: float, day: str, *, known: bool = True):
    return TaxFill(
        id=i,
        ticker="A",
        side=side,  # type: ignore[arg-type]
        quantity=qty,
        price=price,
        fee=0.0,
        filled_at=datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC),
        currency="EUR",
        cost_known=known,
    )


BASELINE = fill(1, "buy", 100, 0.0, "2025-01-10", known=False)


@pytest.mark.parametrize("settings", [US, UK], ids=["lots", "uk_shares"])
def test_selling_baseline_shares_closes_them_at_an_unknown_cost(settings):
    fills = [BASELINE, fill(2, "sell", 100, 12.0, "2025-03-03")]
    [d] = realized_disposals(fills, settings)
    assert d.kind == "long" and d.quantity == pytest.approx(100)
    assert d.proceeds == pytest.approx(1200)
    assert not d.cost_known
    assert d.cost_in_base(lambda a, c, day: a) is None
    assert open_lots(fills, date(2025, 12, 31), settings) == []


@pytest.mark.parametrize("settings", [US, UK], ids=["lots", "uk_shares"])
def test_a_known_buy_keeps_its_cost_beside_baseline_shares(settings):
    fills = [
        BASELINE,
        fill(2, "buy", 50, 8.0, "2025-02-03"),
        fill(3, "sell", 20, 12.0, "2025-03-03"),
    ]
    lots = open_lots(fills, date(2025, 12, 31), settings)
    held = sum(lot.quantity for lot in lots)
    assert held == pytest.approx(130)
    if settings is US:
        # FIFO sells the baseline first, the bought lot keeps its cost
        known = [lot for lot in lots if lot.cost_known]
        assert [(lot.quantity, lot.cost_basis) for lot in known] == [(50, pytest.approx(400))]
    else:
        # one pool: part of its cost is unknown, so all of it is
        assert [lot.cost_known for lot in lots] == [False]


def test_no_wash_sale_is_worked_out_on_an_unknown_cost():
    fills = [
        BASELINE,
        fill(2, "sell", 100, 1.0, "2025-03-03"),
        fill(3, "buy", 100, 1.0, "2025-03-10"),
    ]
    [d] = realized_disposals(fills, US)
    assert d.wash_sale_disallowed == 0.0


def test_an_opening_holding_is_no_replacement_purchase():
    """A loss sold days before the export: its day is no buy, so no wash
    sale takes the loss away."""
    fills = [
        fill(2, "buy", 50, 10.0, "2024-12-02"),
        fill(3, "sell", 50, 6.0, "2025-01-05"),
        BASELINE,
    ]
    [d] = realized_disposals(fills, US)
    assert d.cost_known and d.wash_sale_disallowed == 0.0
    assert d.gain == pytest.approx(-200)
    [lot] = open_lots(fills, date(2025, 12, 31), US)
    assert lot.wash_sale_adjustment == 0.0


@pytest.mark.parametrize("sold", ["2025-01-05", "2025-01-10"], ids=["days_before", "same_day"])
def test_the_uk_day_rules_never_match_an_opening_holding(sold):
    """The export's day is no purchase: a sale the pool explains keeps its
    cost."""
    fills = [
        fill(2, "buy", 50, 10.0, "2024-12-02"),
        fill(3, "sell", 50, 16.0, sold),
        fill(9, "buy", 100, 0.0, "2025-01-10", known=False),
    ]
    [d] = realized_disposals(fills, UK)
    assert d.matching == "section_104" and d.cost_known
    assert d.gain == pytest.approx(300)


def test_files_leave_the_cost_and_gain_empty_and_say_why():
    fills = [BASELINE, fill(2, "sell", 40, 12.0, "2025-03-03")]
    fx = FxRates([])
    [row] = gains_rows(realized_disposals(fills, US), 2025, "EUR", fx)
    assert row["proceeds"] == "480.00"
    assert (row["cost_basis"], row["gain"], row["gain_base"]) == ("", "", "")
    assert row["gap"] == COST_UNKNOWN
    assert row["holding_period"] == ""  # bought on a day nobody told us
    [lot] = open_lot_rows(
        open_lots(fills, date(2025, 12, 31), US),
        date(2025, 12, 31),
        "EUR",
        fx,
        {"A": (date(2025, 12, 31), 15.0)},
    )
    assert lot["market_value"] == "900.00"
    assert (lot["cost_basis"], lot["unrealized_gain"], lot["unrealized_gain_base"]) == ("", "", "")
    assert lot["gap"] == COST_UNKNOWN and lot["holding_period"] == ""


def test_the_pack_names_the_tickers_of_unknown_cost():
    fills = [BASELINE, fill(2, "sell", 40, 12.0, "2025-03-03")]
    rows = gains_rows(realized_disposals(fills, US), 2025, "EUR", FxRates([]))
    gains = PackFile(
        name="gains-2025.csv",
        about="gains",
        columns=GAINS_COLUMNS,
        rows=rows,
        base_column="gain_base",
        kind="gains",
        period="tax year 2025",
    )
    assert gains.unconverted == 0 and gains.cost_unknown == ["A"]
    import io
    import zipfile

    with zipfile.ZipFile(
        io.BytesIO(build_pack([gains], portfolio="p", year=2025, base="EUR", settings=US))
    ) as z:
        readme = z.read("README.txt").decode()
    assert "unknown cost for A" in readme
    assert "no exchange rate" not in readme


def test_estimates_leave_unknown_costs_out_and_count_them():
    fills = [
        BASELINE,
        fill(2, "sell", 40, 12.0, "2025-03-03"),
        fill(3, "buy", 10, 5.0, "2025-04-01"),
    ]
    fills.append(fill(4, "sell", 70, 6.0, "2025-05-01"))
    got = year_tax(fills, US, TaxRatesConfig(), year=2025)
    # the 60 baseline shares left out, 10 bought at 5 and sold at 6 count
    assert got.cost_unknown == 2
    assert got.short_term_gain == pytest.approx(10.0)
    preview = preview_trade(
        fills[:2],
        US,
        TaxRatesConfig(),
        ticker="A",
        side="sell",
        quantity=10,
        price=13.0,
        when=datetime(2025, 6, 1, tzinfo=UTC),
        currency="EUR",
    )
    assert [lot.cost_known for lot in preview.lots] == [False]
    assert preview.realized_gain == 0.0


def test_crypto_of_unknown_cost_leaves_the_flat_rate_estimate_and_is_counted():
    """REQ-BOOKS-TAX-18: crypto taxed apart follows the same rule."""
    cy = TaxSettings(jurisdiction="cy")
    fills = [
        BASELINE,
        fill(2, "sell", 100, 12.0, "2026-03-03"),
        fill(3, "buy", 10, 5.0, "2026-04-01"),
        fill(4, "sell", 10, 6.0, "2026-05-01"),
    ]
    got = year_tax(fills, cy, TaxRatesConfig(), year=2026, crypto={"A"}, crypto_rates={2026: 0.08})
    assert got.cost_unknown == 1
    assert got.crypto_disposals == 1 and got.disposals == 0
    assert got.crypto_gain == pytest.approx(10.0)
    assert got.crypto_tax == pytest.approx(0.8)


def test_only_the_sale_side_of_an_unknown_cost_can_use_an_old_rate():
    """REQ-BOOKS-FX-9: no cost was converted, so its day names no rate."""
    fills = [BASELINE, fill(2, "sell", 40, 12.0, "2025-03-03")]
    sold = realized_disposals(fills, US)
    fresh = FxRates([("EUR", "USD", date(2025, 1, 2), 1.0), ("EUR", "USD", date(2025, 3, 3), 1.1)])
    [row] = gains_rows(sold, 2025, "USD", fresh)
    assert row["gap"] == COST_UNKNOWN and row["stale_rate"] == ""
    assert row["proceeds_base"] == "528.00"
    old = FxRates([("EUR", "USD", date(2025, 1, 2), 1.0)])
    [row] = gains_rows(sold, 2025, "USD", old)
    assert row["stale_rate"] == "EUR to USD rate of 2025-01-02"

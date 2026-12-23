"""REQ-LEAD-COST-6: ten years of monthly fractional buys, then partial
sells. Every fill is one tax lot, and the lots, the gains and the tax files
add up to the fills to the cent."""

from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime, time

import pytest

from stonks.app.tax import TaxService
from stonks.plans.schedule import due_dates
from tests.fixtures.plan_world import PlanWorld

FIRST, LAST = date(2016, 1, 4), date(2025, 12, 31)
BUYS = due_dates(FIRST, "monthly", FIRST, LAST)
#: Day, shares and price of each sell: one ends inside a lot, one at a loss.
SELLS = [
    (date(2024, 3, 15), 41.2345, 131.17),
    (date(2025, 2, 14), 7.0001, 64.03),
    (date(2025, 11, 20), 55.55, 158.9),
]
AMOUNT = 200.0
FEE = 0.35


def _price(i: int) -> float:
    return round(60.0 + i * 0.7 + 9.0 * math.sin(i / 6.0), 2)


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    world = PlanWorld(
        tmp_path_factory.mktemp("lots"), {"WLD.US": lambda _i: 160.0}, LAST, date(2026, 1, 9)
    )
    pid = world.portfolio("Ten years")
    trades = [
        (day, "buy", round((AMOUNT - FEE) / _price(i), 4), _price(i)) for i, day in enumerate(BUYS)
    ] + [(day, "sell", shares, price) for day, shares, price in SELLS]
    with world.state() as state:
        for n, (day, side, shares, price) in enumerate(sorted(trades)):
            at = datetime.combine(day, time(15, 0)).isoformat() + "+00:00"
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, 'WLD.US', ?, ?, 'market',"
                " 'filled', ?, ?, ?)",
                [f"plan:x:{n}", side, shares, at, at, pid],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, 'WLD.US', ?, ?, ?, ?, ?)",
                [f"plan:x:{n}", shares, price, FEE, at, pid],
            )
    return world, pid, trades


def _rows(text: str) -> list[dict[str, str]]:
    """The rows of a tax file, without the notes above them."""
    header, *rows = [r for r in csv.reader(io.StringIO(text)) if r and not r[0].startswith("#")]
    return [dict(zip(header, r, strict=True)) for r in rows]


def test_each_fill_is_one_lot(book):
    world, pid, trades = book
    assert len(BUYS) == 120
    before_sells = TaxService(world.context).open_lots(pid, date(2024, 3, 1))
    bought = [t for t in trades if t[1] == "buy" and t[0] <= date(2024, 3, 1)]
    assert len(before_sells) == len(bought)
    assert len({lot.open_fill_id for lot in before_sells}) == len(bought)
    for lot, (day, _side, shares, price) in zip(before_sells, bought, strict=True):
        assert (lot.acquired, lot.quantity) == (day, pytest.approx(shares, abs=1e-9))
        assert lot.cost_basis == pytest.approx(shares * price + FEE, abs=1e-6)


def test_lots_gains_and_files_add_up_to_the_fills(book):
    world, pid, trades = book
    tax = TaxService(world.context)
    paid = sum(q * p + FEE for _, side, q, p in trades if side == "buy")
    got = sum(q * p - FEE for _, side, q, p in trades if side == "sell")
    shares = sum(q if side == "buy" else -q for _, side, q, _ in trades)

    lots = tax.open_lots(pid, LAST)
    assert sum(lot.quantity for lot in lots) == pytest.approx(shares, abs=1e-6)
    gains = [r for y in (2024, 2025) for r in _rows(tax.gains_csv(pid, y))]
    sold = sum(q for _, side, q, _ in trades if side == "sell")
    # a row in the file is rounded: shares to 6 decimals, money to a cent
    cent = 0.005 * (len(gains) + len(lots) + 1)
    assert sum(float(r["quantity"]) for r in gains) == pytest.approx(sold, abs=1e-6 * len(gains))
    assert sum(float(r["proceeds"]) for r in gains) == pytest.approx(got, abs=cent)
    waiting = sum(lot.wash_sale_adjustment for lot in lots)
    cost_sold = sum(float(r["cost_basis"]) for r in gains)
    held = sum(lot.cost_basis for lot in lots)
    moved = sum(float(r["wash_sale_disallowed"] or 0) for r in gains)
    assert cost_sold + held == pytest.approx(paid + moved, abs=cent)
    assert waiting <= moved + 0.01

    total_gain = sum(float(r["gain"]) for r in gains)
    assert total_gain == pytest.approx(got - cost_sold + moved, abs=cent)
    by_year = [tax.year(pid, y) for y in (2024, 2025)]
    summed = sum(y.short_term_gain + y.long_term_gain for y in by_year)
    assert summed == pytest.approx(total_gain, abs=cent)

    file = _rows(tax.open_lots_csv(pid, LAST))
    assert len(file) == len(lots) == len({lot.open_fill_id for lot in lots})
    assert sum(float(r["quantity"]) for r in file) == pytest.approx(shares, abs=1e-6 * len(file))
    assert sum(float(r["cost_basis"]) for r in file) == pytest.approx(held, abs=cent)


def test_a_partial_sell_leaves_the_rest_of_its_lot(book):
    world, pid, trades = book
    lots = TaxService(world.context).open_lots(pid, LAST)
    first = lots[0]
    whole = next(q for day, side, q, _ in trades if side == "buy" and day == first.acquired)
    assert 0 < first.quantity < whole

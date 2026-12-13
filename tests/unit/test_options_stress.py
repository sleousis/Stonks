"""The option stress grid (REQ-ADV-OPTRISK-6): a book repriced under spot
moves of plus and minus 5, 10 and 20 percent and vol shifts of plus and
minus 10 points."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.options import OptionContract
from stonks.options.risk import (
    STRESS_SPOT_MOVES,
    STRESS_VOL_SHIFTS,
    OptionRiskView,
    stress_grid,
)

AS_OF = date(2025, 10, 1)
EXP = date(2025, 11, 21)
CALL = OptionContract("X.US", EXP, 100.0, "call")
PUT = OptionContract("X.US", EXP, 95.0, "put")


def _view() -> OptionRiskView:
    return OptionRiskView(
        as_of=AS_OF,
        spots={"X.US": 100.0},
        ivs={CALL.contract_id: 0.30, PUT.contract_id: 0.32},
    )


def test_the_default_grid_is_the_stated_moves_and_shifts():
    assert STRESS_SPOT_MOVES == (-0.20, -0.10, -0.05, 0.0, 0.05, 0.10, 0.20)
    assert STRESS_VOL_SHIFTS == (-0.10, 0.0, 0.10)


def test_long_call_gains_with_spot_and_vol():
    grid = stress_grid({CALL.contract_id: 1}, _view())
    assert grid is not None
    assert grid.pnl(0.0, 0.0) == pytest.approx(0.0, abs=1e-9)
    assert grid.pnl(0.20, 0.0) > grid.pnl(0.05, 0.0) > 0 > grid.pnl(-0.05, 0.0)
    assert grid.pnl(0.0, 0.10) > 0 > grid.pnl(0.0, -0.10)
    # a long option loses at most what it is worth now
    assert grid.worst >= -grid.value_now - 1e-6


def test_short_put_with_shares_counts_the_shares():
    book = {PUT.contract_id: -1, "X.US": 100}
    grid = stress_grid(book, _view())
    assert grid is not None
    # shares move one for one: -20% on 100 shares is -2000 before the put
    assert grid.pnl(-0.20, 0.0) < -2000
    assert len(grid.rows) == len(STRESS_SPOT_MOVES)
    assert all(len(r) == len(STRESS_VOL_SHIFTS) for r in grid.rows)


def test_an_unknown_spot_gives_no_grid():
    assert stress_grid({CALL.contract_id: 1}, OptionRiskView(as_of=AS_OF)) is None


def test_vol_never_goes_below_the_floor():
    low = OptionRiskView(as_of=AS_OF, spots={"X.US": 100.0}, ivs={CALL.contract_id: 0.05})
    grid = stress_grid({CALL.contract_id: 1}, low)
    assert grid is not None
    assert grid.pnl(0.0, -0.10) <= 0

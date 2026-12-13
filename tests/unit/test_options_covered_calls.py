"""Covered call yield on held shares (REQ-ADV-OPTVIEW-8)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.options.chain import ChainSnapshot
from stonks.options.covered_calls import covered_call_yield
from stonks.options.ingest import ingest_option_quotes
from stonks.options.store import OptionStore
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource

AS_OF = date(2026, 1, 30)


@pytest.fixture
def chain(lake) -> ChainSnapshot:
    src = SyntheticOptionSource(
        {"UP.US": {AS_OF: 150.0}},
        SyntheticChainSpec(horizon_days=70),
        fixed_strikes={"UP.US": [float(k) for k in range(120, 185, 5)]},
    )
    ingest_option_quotes(src, lake, ["UP.US"], since=AS_OF, until=AS_OF)
    return OptionStore(lake).chain("UP.US", AS_OF)


def test_yield_of_a_thirty_delta_call_on_held_shares(chain):
    row = covered_call_yield(chain, shares=250, delta=0.30, dte=30)
    assert row.status == "ok"
    assert row.contracts == 2  # 250 shares cover two contracts of 100
    assert row.strike is not None and row.strike > 150.0
    assert row.delta == pytest.approx(0.30, abs=0.12)
    assert row.premium is not None and row.premium > 0
    assert row.premium_yield == pytest.approx(row.premium / 150.0)
    assert row.days is not None and 7 <= row.days <= 60
    assert row.annualized_yield == pytest.approx(row.premium_yield * 365 / row.days)
    assert row.income == pytest.approx(row.premium * 100 * 2)


def test_fewer_shares_than_one_contract(chain):
    row = covered_call_yield(chain, shares=60, delta=0.30, dte=30)
    assert row.status == "too_few_shares"
    assert row.contracts == 0 and row.premium_yield is not None and row.income == 0


def test_no_chain():
    empty = ChainSnapshot("UP.US", AS_OF, (), spot=150.0)
    row = covered_call_yield(empty, shares=300, delta=0.30, dte=30)
    assert row.status == "no_call"
    assert row.premium_yield is None

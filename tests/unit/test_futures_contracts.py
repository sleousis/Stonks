"""A futures contract gets a price only when all its fields are known
(REQ-LEAD-FUT-1)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.futures import PRICE_FIELDS, priceable
from stonks.futures.backtest import run_futures_backtest
from stonks.store.futures import load_contracts, upsert_contracts
from tests.unit.futures_fixtures import contract, prices


def test_a_complete_contract_is_priceable_and_becomes_an_instrument() -> None:
    c = contract("ESH25")
    assert c.priceable
    assert c.missing() == ()
    spec = c.to_instrument()
    assert spec.kind == "future"
    assert spec.multiplier == 5.0
    assert spec.underlying == "ES"
    assert spec.expiry == date(2025, 3, 21)
    assert c.notional(2, 5_000.0) == 50_000.0


@pytest.mark.parametrize("name", PRICE_FIELDS)
def test_any_missing_field_means_no_price(name: str) -> None:
    c = contract("ESH25", **{name: None})
    assert not c.priceable
    assert c.missing() == (name,)
    with pytest.raises(ValueError, match=name):
        c.to_instrument()
    ok, refused = priceable([c, contract("ESM25")])
    assert [x.symbol for x in ok] == ["ESM25"]
    assert refused == {"ESH25": (name,)}


def test_the_deadline_is_the_earlier_of_first_notice_and_last_trade() -> None:
    c = contract("ESM25", settlement="physical", first_notice=date(2025, 5, 30))
    assert c.deadline == date(2025, 5, 30)


def test_a_backtest_gives_an_incomplete_contract_no_price_and_says_why() -> None:
    contracts = [contract("ESH25"), contract("ESM25", session=None)]
    result = run_futures_backtest(contracts, prices(["ESH25", "ESM25"]), lambda s: 1.0)
    assert result.refused == {"ESM25": ("session",)}
    assert all(f.symbol != "ESM25" for f in result.fills)
    assert "ESM25" not in set(result.front.dropna())


def test_contracts_are_stored_and_a_later_gap_never_erases_a_known_field(lake) -> None:
    con = lake.con
    assert upsert_contracts(con, [contract("ESM25"), contract("ESH25", initial_margin=None)]) == 2
    upsert_contracts(con, [contract("ESM25", multiplier=None, initial_margin=3_000.0)])
    stored = {c.symbol: c for c in load_contracts(con, root="ES")}
    assert [c.symbol for c in load_contracts(con)] == ["ESH25", "ESM25"]
    assert stored["ESM25"].multiplier == 5.0
    assert stored["ESM25"].initial_margin == 3_000.0
    assert stored["ESM25"].first_notice == date(2025, 6, 20)
    assert stored["ESM25"].priceable
    assert stored["ESH25"].initial_margin is None


def test_a_stored_contract_with_a_missing_field_loads_as_not_priceable(lake) -> None:
    upsert_contracts(lake.con, [contract("ESU25", settlement=None)])
    [c] = load_contracts(lake.con, symbols=["ESU25"])
    assert c.missing() == ("settlement",)

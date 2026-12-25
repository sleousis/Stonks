"""The live options contract checks (REQ-ADV-OPTLIVE-13), run hermetically
on ``FakeIbGateway``.

``tests/integration/live/test_ibkr_options_live.py`` runs the same checks
against a real IB Gateway once the options data add-on is bought. These
tests prove the checks pass on a gateway that answers as IBKR documents,
and fail plainly when the add-on is missing or only delayed quotes come
back, so a live run reports the real cause.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.execution.brokers.ibkr.client import IbOptionSnapshot, IbSnapshot, IbWhatIf
from tests.fakes.ib_gateway import AAPL, T0, FakeIbGateway, option
from tests.integration.live.ibkr_options_checks import (
    ContractCheckError,
    check_chain,
    check_quotes,
    check_what_if,
    vertical_spread,
)

AS_OF = date(2026, 9, 28)
EXP = date(2026, 10, 16)
CONTRACTS = (
    option(2001, "AAPL", EXP, "C", 200.0),
    option(2002, "AAPL", EXP, "C", 205.0),
    option(2003, "AAPL", EXP, "P", 195.0),
)


def _snap(con_id: int, bid: float, ask: float, delta: float) -> IbOptionSnapshot:
    return IbOptionSnapshot(
        con_id=con_id, bid=bid, ask=ask, last=None, time=T0, iv=0.3, delta=delta,
        gamma=0.02, vega=0.2, theta=-0.04, underlying_price=201.0, open_interest=500,
    )  # fmt: skip


def _broker(*, delayed: bool = False) -> tuple[IbkrBroker, FakeIbGateway]:
    gw = FakeIbGateway(contracts=(AAPL, *CONTRACTS))
    gw.snapshot_data[AAPL.contract.con_id] = IbSnapshot(
        AAPL.contract.con_id, 201.0, 200.9, 201.1, T0
    )
    quotes = {2001: (3.0, 3.2, 0.55), 2002: (1.1, 1.3, 0.35), 2003: (1.5, 1.7, -0.3)}
    for con_id, (bid, ask, delta) in quotes.items():
        snap = _snap(con_id, bid, ask, delta)
        gw.option_snapshot_data[con_id] = replace(snap, market_data_type=3) if delayed else snap
    gw.what_if_result = IbWhatIf(420.0, 380.0, 99_000.0, 2.6, "USD")
    broker = IbkrBroker(gw, mode="paper", options_gate=None)
    broker.ensure_ready()
    return broker, gw


def test_the_checks_pass_on_a_gateway_with_live_option_quotes():
    broker, gw = _broker()
    rows = check_chain(broker, "AAPL.US", AS_OF)
    assert len(rows) == 3
    quotes = check_quotes(broker, [r.contract_id for r in rows], AS_OF)
    assert len(quotes) == 3
    combo = vertical_spread(rows, client_id="contract-check")
    assert [leg.side for leg in combo.legs] == ["buy", "sell"]
    assert combo.legs[0].contract.strike < combo.legs[1].contract.strike
    preview = check_what_if(broker, combo)
    assert preview.initial_margin_change == 420.0
    assert not gw.sent  # a what-if never sends an order


def test_an_empty_chain_names_the_missing_data_add_on():
    broker, gw = _broker()
    gw.no_market_data = True
    with pytest.raises(ContractCheckError, match="data add-on"):
        check_chain(broker, "AAPL.US", AS_OF)


def test_delayed_quotes_fail_the_check_with_their_cause():
    broker, _ = _broker(delayed=True)
    rows = broker.option_chain("AAPL.US", AS_OF, max_expiry_days=60, strike_band=0.1)
    with pytest.raises(ContractCheckError, match="delayed"):
        check_quotes(broker, [r.contract_id for r in rows], AS_OF)


def test_a_chain_without_two_calls_of_one_expiry_has_no_spread():
    broker, _ = _broker()
    rows = [r for r in check_chain(broker, "AAPL.US", AS_OF) if r.right == "put"]
    with pytest.raises(ContractCheckError, match="two quoted calls"):
        vertical_spread(rows, client_id="contract-check")

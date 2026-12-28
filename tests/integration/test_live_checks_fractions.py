"""A fraction bought outside Stonks at Interactive Brokers (REQ-LEAD-BUY-10):
``FakeIbGateway``, a real state DB, no network."""

from __future__ import annotations

import pytest

from stonks.app.reconcile import report_view
from stonks.execution.brokers.ibkr.broker import IbkrBroker
from stonks.production.halts import active_halts
from stonks.production.live.checks import whole_share_tickers, whole_shares_only
from stonks.production.live.settings import LiveSettings
from tests.fakes.ib_gateway import AAPL, MSFT, FakeIbGateway
from tests.integration.test_live_checks import MON, PF, bought, check, ib_broker


@pytest.mark.parametrize("allow_manual", [True, False])
def test_a_fraction_beside_stonks_shares_is_not_drift_and_is_named(state, allow_manual):
    gw = FakeIbGateway()
    broker = ib_broker(state, gw)
    bought(state, gw, broker)  # Stonks owns 10 AAPL
    gw.set_position(AAPL, 10.3725)  # the broker's own plan added a fraction

    result = check(state, broker, settings=LiveSettings(allow_manual_trades=allow_manual))

    assert result.status == "clean"
    assert not active_halts(state, MON.date(), portfolio_id=PF)
    external = result.report.external
    assert external["positions"] == {"AAPL.US": pytest.approx(0.3725)}
    assert external["fractions"] == {"AAPL.US": pytest.approx(0.3725)}
    view = report_view(result.report, {})
    assert view.external.fractions == {"AAPL.US": pytest.approx(0.3725)}


def test_a_holding_made_outside_stonks_keeps_its_exact_quantity(state):
    gw = FakeIbGateway()
    broker = ib_broker(state, gw)
    gw.set_position(MSFT, 4.1873)

    result = check(state, broker)

    assert result.status == "clean"
    assert result.report.external["positions"] == {"MSFT.US": 4.1873}
    assert result.report.external["fractions"] == {"MSFT.US": pytest.approx(0.1873)}


def test_ibkr_says_it_takes_whole_shares_only():
    assert IbkrBroker.whole_shares_only is True
    assert not whole_shares_only(object())


def test_a_part_of_a_coin_is_never_read_as_the_persons_fraction():
    """Coins trade in parts, so a part Stonks does not know stays drift."""

    class Whole:
        whole_shares_only = True

    assert whole_share_tickers(Whole(), ["AAPL.US", "BTC-USD.CC"]) == {"AAPL.US"}
    assert whole_share_tickers(object(), ["AAPL.US"]) == frozenset()

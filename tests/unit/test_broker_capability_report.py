"""What a portfolio needs from its broker, and what the broker lacks
(REQ-EXEC-BRK-18). A missing capability reads "not available at this
broker" with what happens to opening orders, never a silent skip."""

from __future__ import annotations

from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.execution.brokers.base import LiveAccountState, Quote, broker_capabilities
from stonks.execution.brokers.capability_report import (
    NOT_AVAILABLE,
    capability_report,
    needed_capabilities,
)


class _AccountOnly:
    """A broker that reports its account and nothing else."""

    def fetch_portfolio(self) -> Portfolio:
        return Portfolio(cash=0.0)

    def place_order(self, order):  # pragma: no cover - not called
        raise NotImplementedError

    def reconcile(self):
        return []

    def fetch_account(self) -> LiveAccountState:  # pragma: no cover - not called
        raise NotImplementedError

    def quotes(self, tickers) -> dict[str, Quote]:  # pragma: no cover - not called
        return {}


def test_a_cash_book_needs_account_quotes_and_executions():
    names = [n.name for n in needed_capabilities(margin=False, allow_short=False)]
    assert names == ["account", "quotes", "executions"]


def test_a_margin_short_book_also_needs_the_what_if_and_borrow():
    names = [n.name for n in needed_capabilities(margin=True, allow_short=True)]
    assert names == ["account", "what_if", "quotes", "borrow", "executions"]


def test_borrow_is_a_named_capability():
    class _Locator:
        def borrow_source(self, fees=None):  # pragma: no cover - not called
            return None

    assert "borrow" in broker_capabilities(_Locator())


def test_missing_capabilities_say_not_available_and_what_happens_to_opens():
    report = capability_report(_AccountOnly(), needed_capabilities(margin=True, allow_short=True))
    by_name = {s.name: s for s in report}
    assert by_name["account"].available and by_name["quotes"].available
    missing = [s for s in report if not s.available]
    assert [s.name for s in missing] == ["what_if", "borrow", "executions"]
    for s in missing:
        assert s.status == NOT_AVAILABLE == "not available at this broker"
        assert s.when_missing
    assert "refused" in by_name["what_if"].when_missing
    assert "refused" in by_name["borrow"].when_missing
    assert by_name["account"].status == "available"


def test_the_simulated_broker_lacks_every_live_capability():
    report = capability_report(
        SimulatedBroker(Portfolio(cash=0.0)), needed_capabilities(margin=False, allow_short=False)
    )
    assert all(not s.available for s in report)

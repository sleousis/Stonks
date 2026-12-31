"""A send with no answer stays ``unknown``, and the submit window stays
shut, until the order is found or proven absent in the broker's open
orders, ended orders and fills (REQ-LEAD-BRK-4)."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime

import pytest

from stonks.core.clock import FakeClock
from stonks.execution.brokers.base import LOOKUP_PLACES, BrokerOpenOrder, Execution
from stonks.execution.order_state import (
    ReconciliationPendingError,
    current_state,
    mark_unknown,
    require_reconciled,
    write_state,
)
from stonks.execution.reconcile import reconcile_orders, unsearched_places

T0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
CID = "2026-09-28:s1:AAPL.US:buy"


@pytest.mark.parametrize(
    "path",
    [
        "stonks.execution.brokers.alpaca:AlpacaBroker",
        "stonks.execution.brokers.ibkr.broker:IbkrBroker",
        "stonks.execution.brokers.etoro.broker:EtoroBroker",
        "stonks.engine.sim_broker:IntradaySimBroker",
        "stonks.options.live.paper:PaperOptionBroker",
    ],
)
def test_every_adapter_says_where_it_looks(path):
    """One that does not would keep a lost order unknown for ever."""
    module, name = path.split(":")
    adapter = getattr(importlib.import_module(module), name)
    assert adapter.order_lookup_covers == frozenset(LOOKUP_PLACES)


def test_an_exchange_says_where_it_looks():
    """A coin order whose answer was lost is found or proven absent too, at
    the exchange and in practice."""
    from stonks.execution.brokers.crypto.profiles.registry import exchange_profiles

    for name, profile in exchange_profiles().items():
        assert profile.lookup_covers == frozenset(LOOKUP_PLACES), name


class LookupOnly:
    """A broker that finds orders by client id and lists nothing else."""

    def __init__(self, covers=()):
        if covers is not None:
            self.order_lookup_covers = frozenset(covers)

    def get_order_state(self, client_id):
        return None

    def place_order(self, order):  # pragma: no cover - never called
        raise AssertionError

    def fetch_portfolio(self):  # pragma: no cover
        raise AssertionError

    def reconcile(self):  # pragma: no cover
        return []


class Listing(LookupOnly):
    """A lookup that misses the order while the broker's lists hold it."""

    def __init__(self, covers=(), open_ids=(), exec_ids=()):
        super().__init__(covers)
        self.open_ids = open_ids
        self.exec_ids = exec_ids

    def open_orders(self):
        return [BrokerOpenOrder("b1", c, "AAPL.US", "buy", 10) for c in self.open_ids]

    def executions(self, since):
        return [Execution(f"e-{c}", c, "AAPL.US", "buy", 1, 100.0, T0) for c in self.exec_ids]


def unknown_order(state):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
        " created_at, updated_at, portfolio_id) VALUES (?, 'AAPL.US', 'buy', 10, 'market',"
        " 'pending', 'x', 'x', 'pf_default')",
        [CID],
    )
    clock = FakeClock(T0)
    write_state(state, CID, "submitted", clock=clock)
    mark_unknown(state, CID, "submit timed out", clock=clock)


def test_a_broker_that_cannot_search_every_place_leaves_the_order_unknown(state):
    unknown_order(state)
    summary = reconcile_orders(LookupOnly(covers=("open",)), state, now=T0)
    assert current_state(state, CID) == "unknown"
    assert summary.unknown_orders == (CID,)
    with pytest.raises(ReconciliationPendingError):
        require_reconciled(state, "pf_default")


def test_absent_from_open_orders_ended_orders_and_fills_means_never_received(state):
    unknown_order(state)
    reconcile_orders(LookupOnly(covers=("open", "closed", "fills")), state, now=T0)
    assert current_state(state, CID) == "rejected"
    require_reconciled(state, "pf_default")  # the window opens again


def test_the_lists_count_as_searched_and_an_order_found_there_stays_unknown(state):
    unknown_order(state)
    found = Listing(covers=("closed",), open_ids=(CID,))
    assert unsearched_places(found, CID, T0) == ("open",)
    reconcile_orders(found, state, now=T0)
    assert current_state(state, CID) == "unknown"

    in_fills = Listing(covers=("closed",), exec_ids=(CID,))
    assert unsearched_places(in_fills, CID, T0) == ("fills",)

    nowhere = Listing(covers=("closed",), open_ids=("other",), exec_ids=("other",))
    assert unsearched_places(nowhere, CID, T0) == ()


def test_a_broker_with_no_scope_searches_nothing():
    assert unsearched_places(LookupOnly(covers=None), CID, T0) == ("open", "closed", "fills")

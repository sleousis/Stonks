"""Manual order guards before anything is placed (REQ-EXEC-MAN-15,
REQ-EXEC-MAN-16): a stale or missing price names its date and the field to
fix, and a broker that trades whole shares refuses a fraction."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from stonks.production.manual import ManualOrderRefused, place_manual_order
from tests.unit import test_manual_orders as base
from tests.unit.test_manual_orders import NOW, WorkingBroker, _book, _order

# the fixtures of the main manual order tests
lake, state, owner, portfolio_id, tick = (
    base.lake, base.state, base.owner, base.portfolio_id, base.tick,
)  # fmt: skip


def test_a_stale_price_names_the_date_of_the_last_close(state, lake, tick, portfolio_id, owner):
    # The lake's closes end on 2026-04-01. Three weeks on they are too old to buy at.
    later = datetime(2026, 4, 22, 15, 0, tzinfo=UTC)
    with pytest.raises(ManualOrderRefused) as caught:
        place_manual_order(
            state, lake, _order(portfolio_id, owner), _book(portfolio_id, owner), tick, now=later
        )
    message = str(caught.value)
    assert "UP.US" in message and "2026-04-01" in message
    assert f"{tick.max_price_staleness_days} days" in message
    assert caught.value.field == "ticker"
    assert state.sql("SELECT client_id FROM orders") == []


def test_a_ticker_with_no_price_at_all_is_refused_on_the_ticker(
    state, lake, tick, portfolio_id, owner
):
    with pytest.raises(ManualOrderRefused, match=r"no price for NOPE\.US") as caught:
        place_manual_order(
            state,
            lake,
            _order(portfolio_id, owner, ticker="NOPE.US"),
            _book(portfolio_id, owner),
            tick,
            now=NOW,
            preview=True,
        )
    assert caught.value.field == "ticker"


def test_a_whole_share_broker_refuses_a_fraction(state, lake, tick, portfolio_id, owner):
    ibkr = replace(tick, broker_kind="ibkr", broker_mode="paper")
    book = _book(portfolio_id, owner, broker=WorkingBroker())
    with pytest.raises(ManualOrderRefused, match="whole shares") as caught:
        place_manual_order(
            state, lake, _order(portfolio_id, owner, quantity=2.5), book, ibkr, now=NOW,
            preview=True,
        )  # fmt: skip
    assert caught.value.field == "quantity"
    out = place_manual_order(
        state, lake, _order(portfolio_id, owner, quantity=3.0), book, ibkr, now=NOW, preview=True
    )
    assert out.status == "preview" and out.quantity == 3.0


def test_a_fractional_paper_book_takes_a_fraction(state, lake, tick, portfolio_id, owner):
    out = place_manual_order(
        state,
        lake,
        _order(portfolio_id, owner, quantity=2.5),
        _book(portfolio_id, owner),
        tick,
        now=NOW,
        preview=True,
    )
    assert out.quantity == 2.5


class _FractionBroker(WorkingBroker):
    """A broker that answers per instrument (REQ-LEAD-BUY-7)."""

    def __init__(self, answers) -> None:
        super().__init__()
        self.answers = answers

    def lot_specs(self, tickers):
        return {t: self.answers[t] for t in tickers if t in self.answers}


def test_a_broker_that_takes_fractions_of_an_instrument_previews_a_fraction(
    state, lake, tick, portfolio_id, owner
):
    from stonks.portfolio.lots import InstrumentLot

    live = replace(tick, broker_kind="ibkr", broker_mode="paper")
    book = _book(portfolio_id, owner, broker=_FractionBroker({"UP.US": InstrumentLot(True)}))
    out = place_manual_order(
        state, lake, _order(portfolio_id, owner, quantity=2.5), book, live, now=NOW, preview=True
    )
    assert out.status == "preview" and out.quantity == 2.5


def test_an_instrument_the_broker_gives_no_answer_for_trades_whole(
    state, lake, tick, portfolio_id, owner
):
    live = replace(tick, broker_kind="ibkr", broker_mode="paper")
    book = _book(portfolio_id, owner, broker=_FractionBroker({}))
    with pytest.raises(ManualOrderRefused, match="whole shares"):
        place_manual_order(
            state, lake, _order(portfolio_id, owner, quantity=2.5), book, live, now=NOW,
            preview=True,
        )  # fmt: skip

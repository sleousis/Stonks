"""One rule marks an option quote (``OptionQuote.mark``): the portfolio
page, the journal and the portfolio Greeks read the same value the chain,
the backtest and the risk rules do."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.app.option_marks import option_marks
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.options.store import OptionStore

DAY = date(2026, 3, 10)
EARLIER = date(2026, 3, 9)
CID = "X.US:2026-04-17:C:100"


def quote(day: date, bid: float | None, ask: float | None, last: float | None) -> OptionQuoteRow:
    return OptionQuoteRow(
        underlying="X.US",
        expiry=date(2026, 4, 17),
        strike=100.0,
        right="call",
        as_of=day,
        bid=bid,
        ask=ask,
        last=last,
    )


@pytest.mark.parametrize(
    ("bid", "ask", "last", "mark"),
    [
        (1.0, 1.2, 0.6, 1.1),  # a market: the mid
        (0.0, 0.1, 0.6, 0.6),  # nobody bids: the last trade
        (1.4, 1.2, 0.6, 0.6),  # crossed: the last trade
        (None, 0.1, 0.6, 0.6),
        (1.0, None, 0.6, 0.6),
    ],
)
def test_a_held_option_is_worth_what_the_chain_says(lake, bid, ask, last, mark):
    store = OptionStore(lake)
    store.upsert_quotes([quote(DAY, bid, ask, last)], "test")
    assert option_marks(lake, [CID]) == {CID: (pytest.approx(mark), DAY)}
    (chained,) = store.quotes("X.US", DAY, DAY)
    assert chained.mark == pytest.approx(mark)


@pytest.mark.parametrize(("bid", "ask"), [(0.0, 0.1), (1.4, 1.2), (None, None)])
def test_a_day_that_gives_no_mark_leaves_the_day_before(lake, bid, ask):
    store = OptionStore(lake)
    store.upsert_quotes([quote(EARLIER, 1.0, 1.2, None), quote(DAY, bid, ask, None)], "test")
    assert option_marks(lake, [CID]) == {CID: (pytest.approx(1.1), EARLIER)}


def test_a_contract_that_never_had_a_mark_is_left_out(lake):
    OptionStore(lake).upsert_quotes([quote(DAY, 0.0, 0.1, None)], "test")
    assert option_marks(lake, [CID, "X.US:2026-04-17:P:90"]) == {}
    assert option_marks(lake, []) == {}

"""Which decision a trade of a test came from (REQ-FLOW-TRACE-2), and what a
preview that failed says (REQ-FLOW-LIVE-10)."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from stonks.app.studio_values import FlowValues, RunNames, _answer, _decided, naive_utc
from stonks.strategies.flow.values import TradeBook
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.series import NameBars
from stonks.values import Ticket
from stonks.values.worker import FAILURES

BOOK, LATER = TradeBook(("A.US",), ()), TradeBook(("B.US",), ())


def _hourly(days: int = 3) -> NameBars:
    frame = synthetic_bars(days * 7, seed=1)
    opens = pd.bdate_range("2024-01-02", periods=days)
    frame["timestamp"] = [d + pd.Timedelta(hours=14 + h) for d in opens for h in range(7)]
    return NameBars.of("N0.US", frame)


def test_the_decision_is_the_candle_before_the_fill() -> None:
    bars = _hourly()
    assert _decided(bars, datetime(2024, 1, 3, 16)) == datetime(2024, 1, 3, 15)
    assert _decided(bars, datetime(2024, 1, 3, 14)) == datetime(2024, 1, 2, 20)
    assert _decided(bars, datetime(2024, 1, 2, 14)) is None
    assert _decided(None, datetime(2024, 1, 3)) is None


def test_two_buys_of_one_day_keep_their_own_books() -> None:
    first, second = datetime(2024, 1, 3, 15), datetime(2024, 1, 3, 19)
    run = RunNames(["N0.US"], False, trades={("N0.US", second): LATER, ("N0.US", first): BOOK})
    assert run.filled("N0.US", second) == second
    # a day alone is the first buy of the day, never of another stock
    assert run.filled("N0.US", datetime(2024, 1, 3)) == first
    assert run.filled("N1.US", datetime(2024, 1, 3)) == datetime(2024, 1, 3)


def test_a_time_with_an_offset_is_read_in_utc() -> None:
    assert naive_utc(datetime(2024, 1, 3, 15, tzinfo=UTC)) == datetime(2024, 1, 3, 15)


@pytest.mark.parametrize("said", list(FAILURES))
def test_a_failed_preview_says_why_in_greek_too(said: str) -> None:
    ticket = Ticket(1, "ann", "d1", "a", None, state="failed", error=said)
    ticket.done.set()
    message = _answer(FlowValues(status="waiting", revision="r"), ticket, 0).message
    assert message is not None
    assert message.en == said and message.el == FAILURES[said] != said

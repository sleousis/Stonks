"""When a flow decides and when it trades, in words (REQ-FLOW-TIME-5, P21).

A test fills every order at the open of the bar after the one it was
decided on (:mod:`stonks.backtest.engine`). The paper portfolios of the daily
trading run do the same while ``[production] paper_fills`` is
``"next_open"``, the default. With ``"close"`` the paper portfolios fill at the
close they decided on, so the words say that the two differ instead of
hiding it.
"""

from __future__ import annotations

from typing import Literal

from stonks.strategies.flow.words import Words

#: How a test fills an order: at the open of the next bar, always.
TEST_FILLS: Literal["next_open"] = "next_open"

_DAILY = Words(
    "Decides after the close, trades at the next open.",
    "Αποφασίζει μετά το κλείσιμο, συναλλάσσεται στο επόμενο άνοιγμα.",
)
_CANDLES = Words(
    "Decides when each candle closes, trades at the open of the next one.",
    "Αποφασίζει όταν κλείνει κάθε κερί, συναλλάσσεται στο άνοιγμα του επόμενου.",
)
_DAILY_SPLIT = Words(
    "Decides after the close. A test trades at the next open, the paper portfolio at that close.",
    "Αποφασίζει μετά το κλείσιμο. Μια δοκιμή συναλλάσσεται στο επόμενο άνοιγμα, το εικονικό "
    "χαρτοφυλάκιο σε εκείνο το κλείσιμο.",
)
_CANDLES_SPLIT = Words(
    "Decides when each candle closes. A test trades at the open of the next one, the paper "
    "portfolio at that close.",
    "Αποφασίζει όταν κλείνει κάθε κερί. Μια δοκιμή συναλλάσσεται στο άνοιγμα του επόμενου, το "
    "εικονικό χαρτοφυλάκιο σε εκείνο το κλείσιμο.",
)


def clock_words(interval: str, paper_fills: Literal["next_open", "close"] = "next_open") -> Words:
    """ "Decides after the close, trades at the next open." for a daily flow
    whose test and paper portfolio both fill at the next open."""
    daily = interval == "1d"
    if paper_fills == TEST_FILLS:
        return _DAILY if daily else _CANDLES
    return _DAILY_SPLIT if daily else _CANDLES_SPLIT

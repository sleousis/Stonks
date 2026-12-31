"""European real-time prices and what they cost in subscriptions
(REQ-LEAD-LIVE-3, REQ-LEAD-LIVE-4), against the vendor's protocol as a
scripted server speaks it."""

from __future__ import annotations

import threading
from datetime import UTC, datetime

import pytest

from stonks.core.stream import Heartbeat, QuoteTick, TradeTick
from stonks.scheduling.calendar import calendar_for_ticker
from stonks.streaming.runner import cap_symbols
from stonks.streaming.settings import EODHD_FEEDS
from stonks.streaming.sources.eodhd_ws import EodhdStreamSource
from tests.fakes.eodhd_ws import FakeEodhdServer, load_messages

EU = ["GSK.LSE", "SAP.XETRA", "ASML.AS", "MC.PA"]


def read(src: EodhdStreamSource, tickers: list[str], want: int) -> list:
    got: list = []
    timer = threading.Timer(10, src.close)
    timer.start()
    try:
        for ev in src.stream(tickers):
            if not isinstance(ev, Heartbeat):
                got.append(ev)
            if len(got) >= want:
                src.close()
    finally:
        timer.cancel()
    return got


def test_four_european_exchanges_stream_over_one_feed():
    script = {"eu": load_messages("eodhd_eu_trades")}
    with FakeEodhdServer(script) as server:
        src = EodhdStreamSource("test-key", url=server.url, heartbeat_seconds=0.2)
        got = read(src, EU, 5)
        assert server.connects == ["eu"]
        assert sorted(server.subscriptions[0][1]) == sorted(EU)
    assert all(isinstance(e, TradeTick) for e in got)
    assert {e.ticker for e in got} == set(EU)
    london = [e.price for e in got if e.ticker == "GSK.LSE"]
    assert london == [1911, 1912.5]  # pence, as the lake keeps London


def test_european_quotes_come_on_their_own_feed():
    script = {
        "eu": load_messages("eodhd_eu_trades"),
        "eu-quote": load_messages("eodhd_eu_quotes"),
    }
    with FakeEodhdServer(script) as server:
        src = EodhdStreamSource("test-key", url=server.url, quotes=True, heartbeat_seconds=0.2)
        got = read(src, ["GSK.LSE", "SAP.XETRA"], 5)
        assert sorted(server.connects) == ["eu", "eu-quote"]
    quotes = [e for e in got if isinstance(e, QuoteTick)]
    assert {(q.ticker, q.bid, q.ask) for q in quotes} == {
        ("GSK.LSE", 1910.5, 1912),
        ("SAP.XETRA", 231.4, 231.5),
    }


def test_every_european_suffix_has_a_calendar_so_its_minutes_and_gaps_are_right():
    suffixes = [s for s, feed in EODHD_FEEDS.items() if feed == "eu"]
    assert len(suffixes) == 14 and {"LSE", "XETRA", "AS", "PA"} <= set(suffixes)
    noon = datetime(2026, 9, 28, 11, 0, tzinfo=UTC)
    for suffix in suffixes:
        assert calendar_for_ticker(f"X.{suffix}").is_open_at(noon), suffix


def test_the_price_comes_from_cboe_only():
    src = EodhdStreamSource("k")
    assert src.venue("AAPL.US") == src.venue("SAP.XETRA") == "Cboe"
    assert src.venue("BTC-USD.CC") is None and src.venue("EURUSD.FOREX") is None
    assert src.volume_coverage("SAP.XETRA") == "venue"


# ---- what a ticker costs (REQ-LEAD-LIVE-3) ------------------------------------------------


@pytest.mark.parametrize(("quotes", "streamed"), [(False, 50), (True, 25)])
def test_the_limit_counts_subscriptions_not_tickers(quotes, streamed):
    """50 subscriptions per key: a US stock with quotes is on two feeds."""
    src = EodhdStreamSource("k", quotes=quotes)
    kept, _left = cap_symbols([f"T{i}.US" for i in range(60)], 50, src.slots)
    assert len(kept) == streamed
    plan = src.plan(kept)
    assert sum(len(symbols) for symbols in plan.values()) == 50


def test_currencies_and_crypto_take_one_each_also_with_quotes():
    src = EodhdStreamSource("k", quotes=True)
    assert [src.slots(t) for t in ("AAPL.US", "SAP.XETRA", "BTC-USD.CC", "EURUSD.FOREX")] == [
        2,
        2,
        1,
        1,
    ]


def test_a_change_across_feeds_frees_the_old_symbols_before_it_adds(monkeypatch):
    """The vendor counts every feed of the key together, so a full stream
    that swaps a US ticker for a European one must let go first."""
    sent: list[tuple[str, str, tuple[str, ...]]] = []
    src = EodhdStreamSource("k")

    class Entry:
        def __init__(self, feed, symbols):
            self.feed, self.symbols = feed, dict(symbols)

    before = src.plan(["A.US", "B.US", "SAP.XETRA"])
    src._open_feeds = {f: Entry(f, s) for f, s in before.items()}  # type: ignore[assignment]
    src._queue = object()  # type: ignore[assignment]
    monkeypatch.setattr(
        src, "_send", lambda e, action, symbols: sent.append((e.feed, action, tuple(symbols)))
    )
    # the feed that gains comes before the feed that loses, in both orders
    assert src.resubscribe(["A.US", "SAP.XETRA", "GSK.LSE"])
    assert src.resubscribe(["A.US", "B.US", "SAP.XETRA"])
    assert sent == [
        ("us", "unsubscribe", ("B",)),
        ("eu", "subscribe", ("GSK.LSE",)),
        ("eu", "unsubscribe", ("GSK.LSE",)),
        ("us", "subscribe", ("B",)),
    ]

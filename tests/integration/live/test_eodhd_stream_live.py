"""Live contract test of the EODHD websocket source (roadmap 21.1).

Gated behind ``STONKS_RUN_LIVE_TESTS=1`` and ``EODHD_API_KEY``. The crypto
feed trades around the clock, so it runs at any hour. The US trade feed only
has trades in market hours and skips outside them. The European one covers
fourteen of the exchanges and is checked on four (REQ-LEAD-LIVE-4). A plan without websocket
access skips on the refused login, never fails.
"""

from __future__ import annotations

import os
import threading
import time

import pytest

from stonks.core.stream import Heartbeat, QuoteTick, TradeTick
from stonks.scheduling.calendar import get_calendar
from stonks.streaming.base import StreamAuthError
from stonks.streaming.sources.eodhd_ws import EodhdStreamSource

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("STONKS_RUN_LIVE_TESTS") != "1",
        reason="set STONKS_RUN_LIVE_TESTS=1 to enable live API tests",
    ),
    pytest.mark.skipif(not os.environ.get("EODHD_API_KEY"), reason="EODHD_API_KEY not set"),
]

WAIT_SECONDS = 45.0


def first_events(src: EodhdStreamSource, tickers: list[str], want: int) -> list:
    got: list = []
    timer = threading.Timer(WAIT_SECONDS, src.close)
    timer.start()
    try:
        for ev in src.stream(tickers):
            if not isinstance(ev, Heartbeat):
                got.append(ev)
            if len(got) >= want:
                src.close()
    except StreamAuthError as exc:
        pytest.skip(f"the EODHD plan has no websocket access: {exc}")
    finally:
        timer.cancel()
    return got


def test_crypto_trades_arrive_with_lake_tickers():
    src = EodhdStreamSource(os.environ["EODHD_API_KEY"], heartbeat_seconds=2.0)
    got = first_events(src, ["BTC-USD.CC", "ETH-USD.CC"], 3)
    assert got, f"no crypto trade in {WAIT_SECONDS:g} s"
    assert all(isinstance(e, TradeTick) for e in got)
    assert {e.ticker for e in got} <= {"BTC-USD.CC", "ETH-USD.CC"}
    assert all(e.price > 0 and abs(e.timestamp.timestamp() - time.time()) < 3600 for e in got)


def test_forex_quotes_arrive():
    src = EodhdStreamSource(os.environ["EODHD_API_KEY"], heartbeat_seconds=2.0)
    got = first_events(src, ["EURUSD.FOREX"], 2)
    if not got:
        pytest.skip("no forex quote (the forex market may be closed)")
    assert all(isinstance(e, QuoteTick) and e.ticker == "EURUSD.FOREX" for e in got)


def test_us_trades_in_market_hours():
    from datetime import UTC, datetime

    if not get_calendar("XNYS").is_open_at(datetime.now(UTC)):
        pytest.skip("the US market is closed")
    src = EodhdStreamSource(os.environ["EODHD_API_KEY"], heartbeat_seconds=2.0)
    got = first_events(src, ["AAPL.US", "MSFT.US"], 3)
    assert got and all(e.ticker in ("AAPL.US", "MSFT.US") for e in got)


#: One large name on each of four European exchanges.
EUROPE = {"XLON": "GSK.LSE", "XETR": "SAP.XETRA", "XAMS": "ASML.AS", "XPAR": "MC.PA"}


def test_european_trades_in_market_hours():
    """REQ-LEAD-LIVE-4: real-time trades of at least three European
    exchanges, in the unit the lake quotes them in (pence in London)."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    tickers = [t for code, t in EUROPE.items() if get_calendar(code).is_open_at(now)]
    if len(tickers) < 3:
        pytest.skip("fewer than three European markets are open")
    src = EodhdStreamSource(os.environ["EODHD_API_KEY"], heartbeat_seconds=2.0)
    got = first_events(src, tickers, 60)
    seen = {e.ticker for e in got}
    assert seen <= set(tickers) and len(seen) >= 3, f"only {sorted(seen)}"
    assert all(e.price > 0 for e in got)
    london = [e.price for e in got if e.ticker == "GSK.LSE"]
    assert all(p > 100 for p in london), "London quotes in pence"

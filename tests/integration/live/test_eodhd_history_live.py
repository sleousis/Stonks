"""Live contract of EODHD's ``history`` address, the source that fills a gap
in the same session (REQ-LEAD-LIVE-10).

It runs with the vendor's public ``demo`` key, which serves AAPL, so it
needs no account. ``EODHD_API_KEY`` is used instead when it is set. It
records what we rely on: closed minutes of the running session, how far back
they reach, and that no parameter reaches further.

First run on 2026-12-23 at 02:43 UTC, after the US after-hours session: 120
bars for AAPL from 21:12 to 02:37 UTC (the newest was 6 minutes old), 120
for TSLA to 02:38, 120 for MCD from 18:38 to 22:54, 120 for SAP on XETRA,
none for BTC-USD. No header or field said what a request costs.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest
import requests

from stonks.scheduling.calendar import get_calendar
from stonks.streaming.base import StreamAuthError
from stonks.streaming.sources.eodhd_history import URL, EodhdRecentMinutes

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("STONKS_RUN_LIVE_TESTS") != "1",
        reason="set STONKS_RUN_LIVE_TESTS=1 to enable live API tests",
    ),
]

KEY = os.environ.get("EODHD_API_KEY") or "demo"
#: The most minutes one answer held when we measured it.
PAGE = 120


@pytest.fixture(scope="module")
def bars():
    try:
        return EodhdRecentMinutes(KEY).fetch("us", "AAPL", "AAPL.US")
    except StreamAuthError as exc:
        pytest.skip(f"the EODHD plan has no live stream: {exc}")


def test_it_serves_closed_minutes_in_order(bars):
    assert bars
    starts = [b.timestamp for b in bars]
    assert starts == sorted(set(starts))
    assert all(s.second == 0 for s in starts)
    assert starts[-1] + timedelta(minutes=1) <= datetime.now(UTC)


def test_it_serves_the_running_session(bars):
    now = datetime.now(UTC)
    session = get_calendar("XNYS").session(now.date())
    if session is None or not session.open + timedelta(minutes=15) < now < session.close:
        pytest.skip("the US session is not running")
    assert now - bars[-1].timestamp < timedelta(minutes=15)


def test_it_reaches_about_two_trading_hours_back_whatever_one_asks(bars):
    assert len(bars) <= PAGE
    old = int((datetime.now(UTC) - timedelta(days=3)).timestamp() * 1000)
    params = {"market": "us", "symbol": "AAPL", "api_token": KEY, "from": old, "limit": 5000}
    again = requests.get(URL, params=params, timeout=20)
    assert again.status_code == 200
    assert len(again.json()) <= PAGE


def test_crypto_and_an_unknown_key_get_nothing():
    if KEY == "demo":
        assert EodhdRecentMinutes(KEY).fetch("crypto", "BTC-USD", "BTC-USD.CC") == []
    with pytest.raises(StreamAuthError):
        EodhdRecentMinutes("not-a-key").fetch("us", "AAPL", "AAPL.US")

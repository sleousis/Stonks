"""EODHD's ``history`` address, the source of same-day minutes
(REQ-LEAD-LIVE-10). The live contract is in
``tests/integration/live/test_eodhd_history_live.py``."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import requests

from stonks.streaming.base import StreamAuthError, StreamDisconnectedError
from stonks.streaming.sources.eodhd_history import EodhdRecentMinutes, parse_minute
from stonks.streaming.sources.eodhd_ws import EodhdStreamSource

KEY = "secret-key"
#: Shaped like the vendor's answer for AAPL on 2026-12-22.
ROW = {"s": "AAPL", "i": "1m", "t": 1782144000000, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5, "v": 9}


def client(body=None, status=200, error=None):
    calls = []

    def get(url, params, timeout):
        calls.append((url, params))
        if error is not None:
            raise error
        return SimpleNamespace(status_code=status, json=lambda: body)

    return EodhdRecentMinutes(KEY, get=get), calls


def test_the_newest_minutes_as_bars_of_the_lake_ticker():
    later = ROW | {"t": ROW["t"] + 60_000}
    recent, calls = client([later, ROW])
    bars = recent.fetch("us", "AAPL", "AAPL.US")
    assert [b.ticker for b in bars] == ["AAPL.US"] * 2
    assert bars[0].timestamp == datetime.fromtimestamp(ROW["t"] / 1000, UTC)
    assert (bars[0].open, bars[0].high, bars[0].low, bars[0].close) == (1.0, 2.0, 0.5, 1.5)
    assert (bars[0].volume, bars[0].coverage) == (9, "venue")
    assert calls[0][1] == {"market": "us", "symbol": "AAPL", "api_token": KEY}


@pytest.mark.parametrize(
    "row",
    [None, "x", {}, ROW | {"i": "5m"}, ROW | {"c": 0}, ROW | {"h": 0.1}, ROW | {"t": None}],
)
def test_a_row_that_is_no_sound_minute_is_left_out(row):
    assert parse_minute(row, "AAPL.US") is None


def test_a_refused_key_is_an_auth_error():
    for status in (401, 403):
        with pytest.raises(StreamAuthError):
            client(status=status)[0].fetch("us", "AAPL", "AAPL.US")


def test_every_other_failure_is_retried_and_never_shows_the_key():
    for recent in (
        client(status=500)[0],
        client(error=requests.ConnectionError(f"https://x/?api_token={KEY}"))[0],
    ):
        with pytest.raises(StreamDisconnectedError) as caught:
            recent.fetch("us", "AAPL", "AAPL.US")
        assert KEY not in str(caught.value)
    assert KEY not in repr(EodhdRecentMinutes(KEY))
    assert client({"message": "no"})[0].fetch("us", "AAPL", "AAPL.US") == []


def test_the_source_serves_stocks_and_not_currencies():
    recent, calls = client([ROW])
    src = EodhdStreamSource(
        KEY, feeds={"US": "us", "LSE": "eu", "CC": "crypto", "FOREX": "forex"}, recent=recent
    )
    assert src.serves_recent("AAPL.US") and src.serves_recent("GSK.LSE")
    assert not src.serves_recent("BTC-USD.CC") and not src.serves_recent("EURUSD.FOREX")
    assert not src.serves_recent("SAP.XETRA")
    src.recent_minutes("GSK.LSE")
    assert calls[0][1]["market"] == "eu" and calls[0][1]["symbol"] == "GSK.LSE"
    assert src.recent_minutes("BTC-USD.CC") == [] and len(calls) == 1


def test_what_the_feeds_volume_covers():
    src = EodhdStreamSource(KEY)
    assert src.volume_coverage("AAPL.US") == "venue"
    assert src.volume_coverage("BTC-USD.CC") == "venue"
    assert src.volume_coverage("EURUSD.FOREX") == "none"

"""EODHD's ``history`` address beside its live stream (REQ-LEAD-LIVE-10).

``GET https://ws.eodhistoricaldata.com/history?market=us&symbol=AAPL`` gives
the newest closed 1m bars of one US or European symbol, oldest first, as
``{"s", "i": "1m", "t" bar start in epoch ms, "o", "h", "l", "c", "v"}``.
The vendor means it for filling a gap after a dropped connection.

What the live test measured on 2026-12-23 with the vendor's public demo
key (``tests/integration/live/test_eodhd_history_live.py`` repeats it):

- It serves the running session. The newest bar was a few minutes old.
- It always answers the newest 120 minutes that had a trade. ``limit``,
  ``from`` and ``to`` change nothing. For a liquid name that is two hours
  back, for a quiet one a whole session.
- Currencies and crypto get an empty list.
- A key the vendor does not know, or whose plan has no live stream, gets
  403. No header says what a request costs.

The volume is the feed's own (one venue), so the bars carry ``venue``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast

import requests

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.streaming.base import StreamAuthError, StreamDisconnectedError

URL = "https://ws.eodhistoricaldata.com/history"
SOURCE = "eodhd"
#: The markets the address serves.
MARKETS: tuple[str, ...] = ("us", "eu")

#: ``(url, params, timeout) -> response`` (``requests.get``).
HttpGet = Callable[..., Any]


class EodhdRecentMinutes:
    def __init__(
        self,
        api_key: str,
        *,
        url: str = URL,
        timeout: float = 10.0,
        get: HttpGet = requests.get,
    ) -> None:
        self._key = api_key
        self.url = url
        self.timeout = timeout
        self._get = get

    def __repr__(self) -> str:
        return f"EodhdRecentMinutes(url={self.url!r})"

    def fetch(self, market: str, symbol: str, ticker: str) -> list[StreamBar]:
        """The newest closed minutes of ``symbol``, as bars of ``ticker``."""
        params = {"market": market, "symbol": symbol, "api_token": self._key}
        try:
            response = self._get(self.url, params=params, timeout=self.timeout)
        except requests.RequestException as exc:
            text = str(exc).replace(self._key, "***")
            raise StreamDisconnectedError(f"EODHD {self.url} did not answer: {text}") from None
        status = int(response.status_code)
        if status in (401, 403):
            raise StreamAuthError(f"EODHD refused the key on {self.url} ({status})")
        if status != 200:
            raise StreamDisconnectedError(f"EODHD {self.url} answered {status}")
        try:
            body: Any = response.json()
        except ValueError:
            raise StreamDisconnectedError(f"EODHD {self.url} sent no JSON") from None
        rows = cast("list[Any]", body) if isinstance(body, list) else []
        bars = [b for b in (parse_minute(r, ticker) for r in rows) if b is not None]
        return sorted(bars, key=lambda b: b.timestamp)


def parse_minute(row: Any, ticker: str) -> StreamBar | None:
    """One vendor row as a bar, ``None`` when it is not a sound 1m bar."""
    if not isinstance(row, dict):
        return None
    msg = cast("dict[str, Any]", row)
    if msg.get("i", "1m") != "1m":
        return None
    try:
        return StreamBar(
            ticker=ticker,
            timestamp=datetime.fromtimestamp(float(msg["t"]) / 1000.0, UTC),
            interval=Interval.MIN_1,
            open=float(msg["o"]),
            high=float(msg["h"]),
            low=float(msg["l"]),
            close=float(msg["c"]),
            volume=round(float(msg.get("v") or 0)),
            source=SOURCE,
            coverage="venue",
        )
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None

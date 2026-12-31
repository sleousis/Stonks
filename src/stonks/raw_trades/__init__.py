"""Raw trades and quotes of a few chosen tickers (REQ-LEAD-TICK-1 to -4).

Off by default. Ticks serve fills, cost estimates and charts only: no
strategy decides on anything shorter than a one minute bar (LEAD19).

- :mod:`stonks.raw_trades.settings`: ``[raw_trades]``, the chosen tickers and limits.
- :mod:`stonks.raw_trades.store`: Parquet day folders, their size, and the oldest
  days going first.
- :mod:`stonks.raw_trades.keeper`: keeps the live stream's trades and quotes.
- :mod:`stonks.raw_trades.history`: past trades from a data vendor, planned first.
- :mod:`stonks.raw_trades.bars`: bars of 1, 5, 15 and 30 seconds.
"""

from stonks.raw_trades.settings import MAX_TICKERS, RawTradeSettings
from stonks.raw_trades.store import RawTradeStore, StoreUsage

__all__ = ["MAX_TICKERS", "RawTradeSettings", "RawTradeStore", "StoreUsage"]

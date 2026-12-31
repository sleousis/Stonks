"""``[raw_trades]`` settings (REQ-LEAD-TICK-1). Off by default.

Example::

    [raw_trades]
    keep = true
    tickers = ["AAPL.US", "MSFT.US"]
    max_days = 90
    max_gb = 50

``keep``, ``tickers``, ``max_days`` and ``max_gb`` can be changed in the
console (System, Settings, Intraday). The live stream reads them again every
few seconds, so no restart is needed.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: Most tickers whose raw trades and quotes are kept. Not a setting: raw
#: ticks of a whole market belong in a data centre.
MAX_TICKERS = 20


class RawTradeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Keep the live stream's trades and quotes of ``tickers``.
    keep: bool = False
    #: The chosen tickers, at most 20. The stream must deliver them too
    #: (``[streaming] tickers``).
    tickers: list[str] = Field(default_factory=list, max_length=MAX_TICKERS)
    dir: str = "data/raw_trades"
    #: Most days of ticks kept. A new day pushes out the oldest.
    max_days: int = Field(default=90, ge=1, le=3_650)
    #: Most disk space all ticks may take, in GB (10^9 bytes).
    max_gb: float = Field(default=50.0, gt=0, le=10_000)
    #: A file is written after this many events or seconds.
    chunk_events: int = Field(default=50_000, ge=1)
    chunk_seconds: float = Field(default=300.0, gt=0)
    #: Where past trades come from (``--source`` ids of the ingest).
    history_source: str = "eodhd"

    @field_validator("tickers")
    @classmethod
    def _clean(cls, tickers: list[str]) -> list[str]:
        names = [t.strip().upper() for t in tickers]
        if not all(names):
            raise ValueError("a ticker is empty")
        return list(dict.fromkeys(names))

    @property
    def max_bytes(self) -> int:
        return int(self.max_gb * 1_000_000_000)

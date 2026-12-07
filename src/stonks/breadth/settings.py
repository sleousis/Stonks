"""``[breadth]``: how the market breadth card is computed (roadmap 23.14)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

#: Exchange codes of US listings: the market code and the venues.
US_EXCHANGES = ("US", "NYSE", "NASDAQ", "NYSE ARCA", "NYSE MKT", "NYSE AMERICAN", "AMEX", "BATS")


class BreadthSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: A stored universe to measure. ``None``: the members of
    #: ``members_index`` when it is stored, else the common stocks listed on
    #: ``stock_exchanges`` with recent bars.
    universe_id: str | None = Field(default=None, max_length=64)
    #: A stored index whose members on the day are measured (point in time).
    #: ``None`` or an index that is not stored: the common stock rule below.
    members_index: str | None = Field(default="sp500", max_length=64)
    #: Without a universe or a stored index: common stocks listed on these
    #: exchanges (codes as stored on ``instruments.exchange``; an instrument
    #: without one is matched by the code after the dot in its id).
    stock_exchanges: tuple[str, ...] = Field(default=US_EXCHANGES, min_length=1, max_length=32)
    #: A stock counts under that rule only with a bar this many calendar
    #: days before the day measured or later, so names that stopped trading
    #: (delisted, suspended) are left out point in time.
    recent_days: int = Field(default=10, ge=1, le=60)
    #: The index for distribution days. ``None`` hides that line.
    index: str | None = Field(default="SPY.US", max_length=32)
    #: Sessions a stock needs before it counts for new highs and lows.
    min_history: int = Field(default=60, ge=2, le=252)
    #: Sessions in the high and low window (252 is about a year).
    high_low_window: int = Field(default=252, ge=20, le=520)
    #: Sessions counted for distribution days (IBD uses 25).
    distribution_window: int = Field(default=25, ge=1, le=100)
    #: An index fall at least this big (0.002 = 0.2 %) on higher volume.
    distribution_drop: float = Field(default=0.002, gt=0.0, lt=0.2)
    #: Calendar days of bars read (enough for the 200 day average).
    lookback_days: int = Field(default=400, ge=60, le=800)
    #: The route waits this long for a fresh value, then answers with the
    #: last known one and its age while the refresh goes on (P49).
    wait_seconds: float = Field(default=1.0, ge=0.0, le=10.0)
    #: A value younger than this is served without a new read. A prices
    #: ingest makes it stale at once.
    fresh_seconds: float = Field(default=900.0, ge=0.0, le=86_400.0)
    #: What the card says the first run takes before one has been timed.
    first_run_seconds: float = Field(default=20.0, gt=0.0, le=3_600.0)

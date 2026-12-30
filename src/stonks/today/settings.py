"""``[today]``: the markets part of the Today page (REQ-UX-TODAY-12 to 15)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class IndexSpec(BaseModel):
    """One index chart: what it is called and which stored series draws it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=40)
    #: The exchange code whose people care about it first (``US``, ``LSE``).
    exchange: str = Field(min_length=1, max_length=16)
    #: The index itself first, then funds that follow it. The first one with
    #: stored bars is drawn, and a fund is always named as a stand-in.
    tickers: tuple[str, ...] = Field(min_length=1, max_length=4)


DEFAULT_INDICES = (
    IndexSpec(name="S&P 500", exchange="US", tickers=("GSPC.INDX", "SPY.US", "VOO.US")),
    IndexSpec(name="Nasdaq 100", exchange="US", tickers=("NDX.INDX", "QQQ.US")),
    IndexSpec(name="Dow Jones", exchange="US", tickers=("DJI.INDX", "DIA.US")),
    IndexSpec(name="Russell 2000", exchange="US", tickers=("RUT.INDX", "IWM.US")),
    IndexSpec(name="FTSE 100", exchange="LSE", tickers=("FTSE.INDX", "ISF.LSE")),
    IndexSpec(name="DAX", exchange="XETRA", tickers=("GDAXI.INDX", "EXS1.XETRA")),
    IndexSpec(name="CAC 40", exchange="PA", tickers=("FCHI.INDX",)),
    IndexSpec(name="AEX", exchange="AS", tickers=("AEX.INDX",)),
    IndexSpec(name="Bitcoin", exchange="CC", tickers=("BTC-USD.CC",)),
)


class TodaySettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: Rows of "What moved": things held come first, then things watched.
    max_held: int = Field(default=5, ge=1, le=20)
    max_watched: int = Field(default=3, ge=0, le=20)
    #: Sessions before the move that say what a usual day looks like.
    usual_days: int = Field(default=20, ge=5, le=120)
    #: A last close this many calendar days behind the newest one is not
    #: called a move: the price has stopped. The same holds for an index chart.
    max_gap_days: int = Field(default=7, ge=1, le=30)
    #: Exchanges listed at most, and the ones shown to a person who follows
    #: nothing yet.
    max_exchanges: int = Field(default=6, ge=1, le=12)
    default_exchanges: tuple[str, ...] = Field(default=("US", "LSE", "XETRA"), max_length=12)
    #: Index charts, in the order they are offered, and how many are drawn.
    indices: tuple[IndexSpec, ...] = Field(default=DEFAULT_INDICES, max_length=24)
    max_indices: int = Field(default=4, ge=0, le=8)
    #: Closes in one index chart (63 is about three months).
    index_sessions: int = Field(default=63, ge=5, le=260)
    #: Headlines listed, how many of one instrument before others get a turn,
    #: and how many days back they go.
    max_headlines: int = Field(default=12, ge=1, le=50)
    headlines_per_ticker: int = Field(default=3, ge=1, le=20)
    headline_days: int = Field(default=5, ge=1, le=30)

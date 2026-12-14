"""Settings for bar validation and source fallback on ingest (roadmap 12.5).

Two ``[ingest.*]`` sub-models, kept out of ``stonks.config`` so the ingest
block owns them; ``Settings`` mounts them as ``ingest.quality`` and
``ingest.fallback``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: Why a bar is set aside (``quarantined_bars.reasons``).
QuarantineReason = Literal[
    "missing_price",
    "non_positive_price",
    "high_below_low",
    "close_out_of_range",
    "duplicate_timestamp",
    "price_spike",
]
QUARANTINE_REASONS: tuple[str, ...] = QuarantineReason.__args__  # type: ignore[attr-defined]


class DataQualityConfig(BaseModel):
    """Bar validation thresholds (``[ingest.quality]``).

    Rows that break a hard rule (missing or non-positive prices, high below
    low, close outside [low, high], duplicate timestamps, one-bar spikes
    that revert) go to ``quarantined_bars`` instead of the bar store.
    Softer findings (a large move that does not revert, calendar gaps, a
    stale or flat series, zero-volume streaks) are warnings only: they can
    be real, so they never drop data.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # A bar is a spike when its log return exceeds both ``spike_sigmas``
    # robust sigmas (1.4826 x MAD of the series' log returns) and
    # ``spike_min_move``, and the next bar takes most of it back.
    spike_sigmas: float = Field(default=10.0, gt=0)
    spike_min_move: float = Field(default=0.25, gt=0)
    # "Takes most of it back": the two log returns cancel to within this
    # fraction of the first. Bad ticks revert fully; a real squeeze (GME
    # +135% then -44%) does not, and stays.
    spike_reversal_tolerance: float = Field(default=0.1, gt=0, lt=1)
    # Asset classes the spike rule runs on. Bond "prices" are often yields
    # near zero, where relative moves are meaningless. A ticker without a
    # known class counts as equity (the instruments default).
    spike_asset_classes: list[str] = Field(default_factory=lambda: ["equity", "crypto"])
    # Asset classes whose values may be zero or negative: bond yields
    # (Bunds 2019-21) and futures (WTI, April 2020).
    allow_non_positive: list[str] = Field(default_factory=lambda: ["bond", "commodity"])
    # Floor for the robust sigma, so a nearly flat series does not turn
    # every tick into a spike.
    min_sigma: float = Field(default=0.005, gt=0)
    # Returns needed (history + batch) before spikes are judged at all.
    min_history_bars: int = Field(default=20, ge=2)
    # How many stored bars before the batch are read as context.
    history_bars: int = Field(default=60, ge=0)
    # Relative slack for close vs [low, high] (vendor rounding).
    range_tolerance: float = Field(default=0.0005, ge=0)
    # Daily series whose newest bar is older than this (calendar days
    # before the requested end, or today) are flagged stale.
    stale_after_days: int = Field(default=7, ge=1)
    flat_price_streak: int = Field(default=10, ge=2)
    zero_volume_streak: int = Field(default=5, ge=2)
    # Alert (via the Notifier) when a run quarantines at least this many
    # rows (0 disables), when at least this many tickers carry warnings
    # (0 disables), and whenever a fallback source supplied data.
    alert_quarantined_rows: int = Field(default=1, ge=0)
    alert_warned_tickers: int = Field(default=5, ge=0)
    alert_on_fallback: bool = True
    # REQ-DATA-ADJ-5: cross-check the split calendar against price jumps.
    # A recorded split whose split-corrected return stays further than
    # ``split_match_tolerance`` (log) from zero is ``unconfirmed_split``; a
    # move of at least ``spike_min_move`` within ``split_jump_tolerance``
    # (log) of a common ratio, with no split record, is ``unrecorded_split``.
    # Both are warnings only. An empty class list turns the check off.
    split_check_asset_classes: list[str] = Field(default_factory=lambda: ["equity"])
    split_match_tolerance: float = Field(default=0.15, gt=0)
    split_jump_tolerance: float = Field(default=0.02, gt=0)
    # Forward ratios (new shares per old); each reverse ratio 1/r counts too.
    split_common_ratios: list[float] = Field(
        default_factory=lambda: [1.5, 2.0, 3.0, 4.0, 5.0, 8.0, 10.0, 15.0, 20.0, 25.0, 50.0]
    )
    # REQ-DATA-QUAL-14: a bulk day on which at least this share of an
    # exchange's tickers repeat the day before's close is ``stale_bulk_day``
    # (a vendor resending yesterday's file). Judged only when at least
    # ``stale_bulk_min_tickers`` tickers have a close to compare. ``None``
    # turns the rule off.
    stale_bulk_share: float | None = Field(default=0.8, gt=0, le=1)
    stale_bulk_min_tickers: int = Field(default=50, ge=1)
    # REQ-DATA-ING-11: a bar run that stores bars for fewer than
    # ``(1 - volume_drop_tolerance)`` of the tickers it asked for raises a
    # ``volume_drop`` warning and an alert. Runs under
    # ``volume_drop_min_tickers`` tickers are not judged. A tolerance of 1
    # turns the check off.
    volume_drop_tolerance: float = Field(default=0.5, ge=0, le=1)
    volume_drop_min_tickers: int = Field(default=20, ge=1)


class IngestRequestLimits(BaseModel):
    """Bounds on one ingest request (``[ingest.requests]``,
    REQ-DATA-ING-14). A larger request is refused with 422 naming the
    limit, so one call can never queue an unbounded job."""

    model_config = ConfigDict(extra="forbid")

    max_tickers: int = Field(default=5000, ge=1)


class FallbackConfig(BaseModel):
    """Secondary source per primary (``[ingest.fallback]``), e.g.
    ``sources = { eodhd = "yahoo" }``: a ticker whose bar fetch soft-fails
    on the primary is retried once on the fallback. Empty (the default)
    disables fallback."""

    model_config = ConfigDict(extra="forbid")

    sources: dict[str, str] = Field(default_factory=dict)

    def for_primary(self, primary_id: str) -> str | None:
        fallback = self.sources.get(primary_id)
        if fallback is None or fallback == primary_id:
            return None
        return fallback


class AnswerGuardConfig(BaseModel):
    """Size limits on vendor answers (``[sources.guard]``, REQ-DATA-SRC-14).

    Every :class:`~stonks.ingest.sources.base.DataSource` applies them, so
    one bad answer is refused for its ticker instead of exhausting memory.
    A JSON answer larger than ``max_answer_bytes`` is refused before it is
    parsed. A bar answer with more rows than its requested range can hold
    (calendar days, or bars a day holds for intraday, times
    ``row_slack`` plus ``extra_rows``) is refused. An answer with no start
    date is capped at ``max_rows_open_range`` daily rows. A bulk day drops
    only the tickers with more than ``extra_rows + 1`` rows.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    max_answer_bytes: int = Field(default=256 * 1024 * 1024, ge=1024)
    row_slack: float = Field(default=2.0, ge=1.0)
    extra_rows: int = Field(default=5, ge=0)
    # About 160 years of calendar days.
    max_rows_open_range: int = Field(default=60_000, ge=1)

"""``[status_board]`` settings: how ``GET /api/status/components`` reads
each component, and the limits its up, degraded and down rules use.

The status page itself runs outside the app (``deploy/status``) and reads
that route with a ``status_probe`` API token, which never lives in TOML.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = ["STALE_MARGIN_SECONDS", "StatusBoardConfig"]

#: How much longer than the longest refresh a reading stays trusted.
STALE_MARGIN_SECONDS = 120.0


class StatusBoardConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The public status page (for example ``https://host.ts.net:8443/``).
    #: The console's account menu links to it when set.
    page_url: str | None = Field(default=None, max_length=500, pattern=r"^https?://\S+$")
    #: Longest wait of the whole answer for fresh readings, all components
    #: read in parallel (P49). A slower check keeps running in the
    #: background and its last reading is served with its age.
    response_budget_seconds: float = Field(default=0.8, gt=0, le=10)
    #: A reading younger than this is served without a new check.
    refresh_seconds: float = Field(default=30.0, ge=0, le=3600)
    #: The price freshness check reads the lake: at most this often.
    freshness_refresh_seconds: float = Field(default=600.0, ge=0, le=86400)
    #: The backup list reads the backup folder: at most this often.
    backups_refresh_seconds: float = Field(default=900.0, ge=0, le=86400)
    #: A component with no fresh reading for this long shows ``unknown``.
    #: Must outlast every refresh above by ``STALE_MARGIN_SECONDS``, or a
    #: reading would turn unknown while its normal refresh runs.
    stale_after_seconds: float = Field(default=1800.0, gt=0)
    #: The whole answer is reused for this long: the status page polls the
    #: route once per component each minute, and one read serves them all.
    response_cache_seconds: float = Field(default=20.0, ge=0, le=300)
    #: The exchange calendar that says when data and ticks are late (holidays
    #: and weekends left out) and when the broker must answer.
    calendar: str = Field(default="XNYS", min_length=1, max_length=20)

    # ---- data ------------------------------------------------------------------
    #: The market data vendor's source id in ``ingest_runs``.
    vendor_source: str = Field(default="eodhd", min_length=1, max_length=40)
    #: Backfill counts older than this are degraded.
    backfill_stale_minutes: float = Field(default=5.0, gt=0)
    #: The vendor's daily allowance is degraded at or below this share left.
    allowance_low_fraction: float = Field(default=0.1, ge=0, le=1)
    #: A one-row lake read slower than this is degraded.
    lake_slow_seconds: float = Field(default=0.5, gt=0)
    #: The newest good scheduled daily prices ingest older than this, in
    #: trading days of ``calendar``, is degraded ...
    ingest_late_hours: float = Field(default=26.0, gt=0)
    #: ... and older than this is down.
    ingest_down_hours: float = Field(default=50.0, gt=0)

    # ---- research --------------------------------------------------------------
    #: The oldest queued lab job older than this is degraded ...
    queue_slow_minutes: float = Field(default=30.0, gt=0)
    #: ... and older than this, with nothing running, is down.
    queue_down_minutes: float = Field(default=120.0, gt=0)

    # ---- trading ---------------------------------------------------------------
    #: The newest tick older than this, in trading days, is degraded.
    tick_late_hours: float = Field(default=26.0, gt=0)
    #: The newest reconcile run older than this, in trading days, is degraded.
    reconcile_late_hours: float = Field(default=26.0, gt=0)

    # ---- notifications ---------------------------------------------------------
    #: Deliveries of the last this many hours count.
    delivery_window_hours: float = Field(default=1.0, gt=0)
    #: A pending delivery older than this is degraded.
    delivery_pending_minutes: float = Field(default=10.0, gt=0)
    #: A failure share above this is degraded (every one failed is down).
    delivery_degraded_fraction: float = Field(default=0.2, ge=0, le=1)
    #: The Telegram bot's last good poll older than this is degraded ...
    telegram_late_minutes: float = Field(default=3.0, gt=0)
    #: ... and older than this is down.
    telegram_down_minutes: float = Field(default=15.0, gt=0)

    # ---- platform --------------------------------------------------------------
    #: A ``SELECT 1`` on the state database slower than this is degraded.
    state_slow_seconds: float = Field(default=0.2, gt=0)
    #: The newest backup older than this (or none yet) is degraded ...
    backup_late_hours: float = Field(default=26.0, gt=0)
    #: ... and older than this is down.
    backup_down_hours: float = Field(default=72.0, gt=0)

    @model_validator(mode="after")
    def _stale_outlasts_refreshes(self) -> StatusBoardConfig:
        longest = max(
            self.refresh_seconds, self.freshness_refresh_seconds, self.backups_refresh_seconds
        )
        if self.stale_after_seconds < longest + STALE_MARGIN_SECONDS:
            raise ValueError(
                f"stale_after_seconds ({self.stale_after_seconds:g}) must exceed the longest"
                f" refresh ({longest:g}) by at least {STALE_MARGIN_SECONDS:g} seconds"
            )
        return self

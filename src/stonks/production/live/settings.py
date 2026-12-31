"""``[production.live]``: settings of live trading that are not risk rules
(roadmap Phase 19).

The live safeguards' limits are risk rules and sit under
``[production.risk.rules.<rule>]`` (``capital_ramp``,
``live_notional_caps``, ``price_band``, ``max_orders_per_run``,
``account_rules``), so portfolio overrides can only tighten them. The
amount Stonks may trade per live portfolio is not a setting: the owner
sets it by hand (``production.live.allocation``).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CryptoSubmitSettings(BaseModel):
    """``[production.live.submit.crypto]``: the submit window of live coin
    orders (REQ-LEAD-COIN-2). Coins trade on every day, so their window
    opens after the daily close at 00:00 UTC on all seven days. The
    ``crypto_live_submit`` jobs fire inside it."""

    model_config = ConfigDict(extra="forbid")

    #: The window opens this many minutes after 00:00 UTC.
    after_close_minutes: int = Field(default=5, ge=0, le=600)
    #: ... and stays open this many minutes. A ticket not sent by then
    #: expires, and the next trading run decides afresh.
    window_minutes: int = Field(default=120, ge=1, le=1380)

    @model_validator(mode="after")
    def _inside_one_day(self) -> CryptoSubmitSettings:
        if self.after_close_minutes + self.window_minutes > 1440:
            raise ValueError("the crypto submit window must end within the day")
        return self


class SubmitSettings(BaseModel):
    """``[production.live.submit]``: when the ``live_submit`` job sends the
    tickets a live book decided after the close (roadmap 19.8). Stock
    tickets follow their exchange's calendar. Coin tickets follow ``crypto``
    (REQ-LEAD-COIN-2, -3)."""

    model_config = ConfigDict(extra="forbid")

    #: The window of live coin orders, after the 00:00 UTC close.
    crypto: CryptoSubmitSettings = Field(default_factory=CryptoSubmitSettings)

    #: The exchange calendar whose next open the window leads up to, for a
    #: ticket whose exchange has no calendar of its own (and every ticket
    #: when ``per_exchange`` is off).
    calendar: str = "XNYS"
    #: Each ticket uses the window and deadline of its own instrument's
    #: exchange (REQ-LEAD-START-5): a Xetra ticket goes out before the
    #: Xetra open and a New York ticket before the New York open.
    per_exchange: bool = True
    #: The window opens this many minutes before the next session's open.
    #: The ``live_submit`` job fires at the same moment.
    window_minutes: int = Field(default=20, ge=1, le=600)
    #: Tickets expire this many minutes before the open: the last moment an
    #: opening-auction order is still taken. A ticket not sent by then is
    #: never sent late, and the next tick decides afresh.
    deadline_minutes: int = Field(default=2, ge=0, le=120)

    @model_validator(mode="after")
    def _window_before_deadline(self) -> SubmitSettings:
        if self.deadline_minutes >= self.window_minutes:
            raise ValueError("deadline_minutes must be less than window_minutes")
        return self


class StageGateSettings(BaseModel):
    """``[production.live.stages]``: what each stage gate asks for (roadmap
    19.9, design section 1). A promotion needs every check to pass. A dirty
    week raises an alert but never changes the stage or the allocation."""

    model_config = ConfigDict(extra="forbid")

    #: Gate 1 (sim_paper to gateway_readonly): paper days every live
    #: subscription must have finished (the auto gate's 20).
    min_paper_days: int = Field(default=20, ge=0)
    #: The read-only gateway gate (gateway_readonly to broker_paper,
    #: REQ-EXEC-STAGE-14): sessions recorded at the read-only stage, the
    #: last this many all clean and every one reconciled.
    min_gateway_readonly_sessions: int = Field(default=5, ge=0)
    #: Gate 2 (broker_paper to live_small): sessions recorded in broker_paper.
    min_broker_paper_sessions: int = Field(default=20, ge=0)
    #: ... and the last this many sessions all clean (4 weeks).
    broker_paper_clean_sessions: int = Field(default=20, ge=0)
    #: At an exchange with no test account the practice stage counts the
    #: same sessions, and each order type must have passed the exchange's
    #: check-only mode this many days ago at most (REQ-LEAD-COIN-18).
    order_check_max_age_days: int = Field(default=7, ge=1)
    #: Gate 3 (live_small to live_scale): sessions recorded in live_small (8 weeks).
    min_live_small_sessions: int = Field(default=40, ge=0)
    #: ... the last this many sessions all clean (6 weeks).
    live_small_clean_sessions: int = Field(default=30, ge=0)
    #: ... at least this many filled live orders.
    min_live_fills: int = Field(default=30, ge=0)
    #: A clean session rejects fewer than this share of the orders sent.
    max_reject_rate: float = Field(default=0.02, ge=0, le=1)
    #: A tracking error vs the model book (annualised) above this fails a
    #: gate. ``None``: reported only.
    max_tracking_error: float | None = Field(default=None, gt=0)
    #: Sessions in a week, for the bad-week alert.
    week_sessions: int = Field(default=5, ge=1, le=10)
    #: Gates 2 and 3 need a passing kill switch drill (``stonks halts
    #: drill``) for the portfolio, or a global one, within this many days.
    drill_max_age_days: int = Field(default=30, ge=1)
    #: Gate 2 needs each rehearsal of design section 1 (re-authentication,
    #: gateway restart, forced disconnect, broker outage) passed at the
    #: broker within this many days (REQ-EXEC-STAGE-7).
    rehearsal_max_age_days: int = Field(default=90, ge=1)
    #: Gates 2 and 3 need a passing time-off drill (the PC off for a full
    #: session with open broker-paper positions) within this many days, so
    #: once a year after the first real money (REQ-EXEC-DOWN-8).
    downtime_drill_max_age_days: int = Field(default=365, ge=1)
    #: Gates past the read-only stage need at least this share of the
    #: stage's submit windows up: the gateway connected, logged in and on
    #: the right account (REQ-EXEC-STAGE-6). No window checked yet does not
    #: block.
    min_window_uptime: float = Field(default=0.95, ge=0, le=1)
    #: Before ``live_small`` the gate report works out, for the amount set
    #: for the portfolio, the expected yearly cost and the share of
    #: broker-paper orders that would round to zero shares, and warns
    #: without blocking above these (REQ-LEAD-START-6).
    warn_yearly_cost_share: float = Field(default=0.01, gt=0, le=1)
    warn_zero_share_orders: float = Field(default=0.10, gt=0, le=1)
    #: The commission schedule the expected cost uses
    #: (``backtest.commissions``).
    cost_schedule: str = "ibkr_tiered"


class ReconcileSettings(BaseModel):
    """``[production.live.reconcile]``: the cash and broker statement
    comparisons of the end-of-day check (roadmap 19.15)."""

    model_config = ConfigDict(extra="forbid")

    #: Compare the broker's change in cash and settled cash since the last
    #: end-of-day check with the change Stonks can explain.
    compare_cash: bool = True
    #: A cash difference up to the larger of this many currency units and
    #: ``cash_tolerance_fraction`` of net liquidation is noise.
    cash_tolerance: float = Field(default=1.0, ge=0.0)
    cash_tolerance_fraction: float = Field(default=0.0001, ge=0.0, le=0.1)
    #: A cash difference only warns: the owner's own trades, deposits and
    #: interest move the same cash. ``true`` makes it drift (halt and pause).
    cash_is_drift: bool = False
    #: Compare the broker's statement (IBKR Flex, when configured) with
    #: Stonks' fills for its own orders.
    compare_statement: bool = True
    #: Compare our settled cash and day trade count with the broker's, as an
    #: account rule uses them (REQ-EXEC-REC-9). The stricter one always wins.
    compare_rules: bool = True
    #: A commission difference up to this much is noise.
    commission_tolerance: float = Field(default=0.01, ge=0.0)
    #: Check each month that ended against the statement and mark it
    #: Checked against the broker or say how many items differ
    #: (REQ-LEAD-SEAL-7). Runs in the end-of-day check, never fails it.
    monthly_check: bool = True
    #: How many ended months the end-of-day check looks at again.
    monthly_lookback_months: int = Field(default=3, ge=1, le=24)
    #: A fill price difference up to this fraction of the price is noise.
    price_tolerance: float = Field(default=0.0001, ge=0.0, le=0.1)
    #: A dividend or cash flow difference up to this much is noise.
    amount_tolerance: float = Field(default=0.01, ge=0.0)
    #: Days from a dividend's ex-date to the latest payment that matches it.
    dividend_lag_days: int = Field(default=45, ge=0, le=180)
    #: Days a deposit or withdrawal may sit apart from the statement's date.
    flow_lag_days: int = Field(default=5, ge=0, le=31)


class ResumeCheckSettings(BaseModel):
    """``[production.live.resume]``: the checks shown before a kill switch
    is resumed (roadmap 23.15). A failed check refuses the resume unless
    the person overrides it, which is audited."""

    model_config = ConfigDict(extra="forbid")

    #: The account's net liquidation must be at least this multiple of its
    #: largest position's value.
    min_equity_multiple: float = Field(default=1.5, gt=0)


class ReplaySettings(BaseModel):
    """``[production.live.replay]``: before a book starts, restarts or moves
    up a stage, its strategies are replayed over the last sessions (roadmap
    23.15). The replay blocks when they made no decision at all or failed
    on every call. It never looks at profit or loss."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Sessions replayed, the newest first.
    sessions: int = Field(default=5, ge=1, le=60)
    #: Seconds the replay may take. Past it the replay stops and blocks
    #: with "replay took too long, try again" (REQ-ACCT-OPS-4).
    time_limit_seconds: float = Field(default=30.0, gt=0, le=600)


class TcaAlertSettings(BaseModel):
    """``[production.live.tca_alert]``: tell the owner and the admins when
    live orders cost more than the cost model expects (REQ-EXEC-OPS-5),
    over the whole portfolio, one strategy or one order type."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: The newest filled real-money orders measured together. A strategy or
    #: an order type needs this many of its own.
    fills: int = Field(default=20, ge=5)
    #: The gap (realised shortfall minus the estimate, in bps of the traded
    #: value) that is still fine. It alerts when the whole 95% interval of
    #: the mean gap lies above it, so one bad fill never does.
    band_bps: float = Field(default=5.0, ge=0.0)


class ReturnGapAlertSettings(BaseModel):
    """``[production.live.return_gap_alert]``: tell a portfolio's owner when
    the part of the gap between its real result and its replayed test that
    no cause explains passes a share of its value over a run of sessions
    (REQ-LEAD-GAP-11). An alarm only: trading goes on."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: The run of sessions added up.
    sessions: int = Field(default=20, ge=5)
    #: The unexplained part, in percent of the value at the start of the run,
    #: that is still fine. 0.5% is a first guess.
    limit_pct: float = Field(default=0.5, gt=0.0)


class StopAlertSettings(BaseModel):
    """``[production.live.stop_alert]``: tell the owner when a filled
    real-money entry still has no stop the broker confirmed
    (REQ-EXEC-DOWN-4). Only with protective stops on."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Minutes from the fill to the alert. ``live_stops`` places the stops
    #: 30 minutes after the open, so a shorter wait would alert each day.
    after_minutes: int = Field(default=60, ge=5, le=1440)


class LiveSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The broker account is shared with the owner's own trading. Stonks
    #: only trades the positions it opened (ownership by attribution), and
    #: reconciliation does not count the owner's positions or orders as
    #: drift. ``false`` treats any position or order Stonks did not make as
    #: drift (roadmap 19.5).
    allow_manual_trades: bool = True
    #: The data sources whose daily bars real money may open a position on.
    #: A fallback source (``[ingest.fallback]``) serves everything else, and
    #: is never one of them unless it is named here (DATA11,
    #: ``docs/vendor-loss.md``).
    price_sources: list[str] = Field(default_factory=lambda: ["eodhd"], min_length=1)
    #: Live books decide after the close and write order tickets, which the
    #: ``live_submit`` job sends in the submit window (roadmap 19.8). Off:
    #: an auto book sends its orders at once, and they wait at the broker
    #: for the next open. Books with an
    #: ``approve`` subscription, and every close of a runaway run, always
    #: use tickets.
    submit_in_window: bool = False
    submit: SubmitSettings = Field(default_factory=SubmitSettings)
    #: Reconciliation checks in a row that could not reach the broker, on
    #: this many distinct sessions, before the portfolio's auto
    #: subscriptions pause. A shorter outage only skips the day (19.5).
    outage_pause_after_sessions: int = Field(default=2, ge=1)
    #: A short opening order for a name the borrow source marks hard to
    #: borrow, or whose yearly borrow fee is at or above this fraction,
    #: waits for a person as a ticket held ``hard_to_borrow``, even in an
    #: auto book (roadmap 19.16).
    hard_to_borrow_fee_rate: float = Field(default=0.03, ge=0.0)
    #: The start-of-day check cancels day and opening-auction orders whose
    #: session is over, by the exchange's own calendar, so an old decision
    #: never fills late. The owner is told of each one. An order sent after
    #: the last close waits for the coming open and stays. (Orders that open
    #: a position are cancelled under a halt whatever this says.)
    cancel_stale_orders: bool = True
    stages: StageGateSettings = Field(default_factory=StageGateSettings)
    reconcile: ReconcileSettings = Field(default_factory=ReconcileSettings)
    resume: ResumeCheckSettings = Field(default_factory=ResumeCheckSettings)
    replay: ReplaySettings = Field(default_factory=ReplaySettings)
    tca_alert: TcaAlertSettings = Field(default_factory=TcaAlertSettings)
    return_gap_alert: ReturnGapAlertSettings = Field(default_factory=ReturnGapAlertSettings)
    stop_alert: StopAlertSettings = Field(default_factory=StopAlertSettings)

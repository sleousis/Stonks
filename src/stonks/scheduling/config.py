"""``[scheduler]`` settings (roadmap 12.2-12.3).

``Settings.scheduler`` (the ``[scheduler]`` table).

Example::

    [scheduler]
    catch_up = "latest"          # none | latest | all
    max_catch_up_runs = 3
    catch_up_window_hours = 72

    [[scheduler.jobs]]
    name = "tick"
    action = "tick"
    deadline_minutes = 60
    ping_url_env = "STONKS_PING_TICK"   # healthchecks.io-style URL, kept in .env
    trigger = { type = "session", calendar = "XNYS", anchor = "close", offset_minutes = 45 }

Listing ``[[scheduler.jobs]]`` replaces the default job list entirely.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from datetime import time
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

CatchUpPolicy = Literal["none", "latest", "all"]
SchedulerBackend = Literal["auto", "api", "in_process", "local"]
#: Scheduler lanes: each runs its jobs one at a time on its own thread.
SchedulerLane = Literal["trading", "general"]
TRADING_LANE: SchedulerLane = "trading"
GENERAL_LANE: SchedulerLane = "general"
#: The jobs a trading day depends on: splits and prices in, the price alerts,
#: the second price check and the regular investing plans on them, the tick,
#: orders out. One lane keeps them in that order, so a slow price ingest holds
#: the others back instead of letting them read an old lake.
DEFAULT_TRADING_ACTIONS: tuple[str, ...] = (
    "ingest_metadata",
    "ingest_prices",
    "price_alerts",
    "price_check",
    "plans",
    "tick",
    "live_submit",
)
#: Jobs whose run can send, change or cancel orders of a book that trades
#: real money: the trading run, ticket submission, protective stops, algo
#: slices and live options.
LIVE_ORDER_ACTIONS = frozenset(
    {"tick", "live_submit", "live_stops", "algo_slices", "options_live", "options_strategies"}
)
#: Jobs without ``retries`` that may still run twice for the same day: the
#: trading run (its orders carry the same ids and are never sent twice), and
#: the checks and alerts that report each finding once.
REPEATABLE_ACTIONS = frozenset({"tick", "price_alerts", "price_check", "screen_alerts"})
ResolvedBackend = Literal["api", "in_process", "local"]


class SessionTriggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["session"] = "session"
    calendar: str = "XNYS"
    anchor: Literal["open", "close"] = "close"
    offset_minutes: int = 0


class DailyTriggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["daily"] = "daily"
    at: time
    timezone: str = "UTC"
    #: 0 = Monday ... 6 = Sunday; omitted = every day.
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = None
    #: Only fire on this calendar's trading days.
    calendar: str | None = None


class IntervalTriggerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["interval"] = "interval"
    every_minutes: int = Field(gt=0)


TriggerConfig = Annotated[
    SessionTriggerConfig | DailyTriggerConfig | IntervalTriggerConfig,
    Field(discriminator="type"),
]


class JobConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    #: A registered job action (``ingest_prices``, ``tick``, ``health``,
    #: ``report``, ``universes_refresh``, ``backup``, ``connections_sync``,
    #: ``price_alerts``, ``screen_alerts``, ``calendars_refresh``,
    #: ``model_retrain``, ``lab_verify``, ``ideas_recheck``, ``backfill_topup``,
    #: ``backfill_refresh``, ``account_cleanup``, ``retention``, ``api_housekeeping``, ``lab_stalls``, ``speed_check``,
    #: ``strategy_reviews``, ``offsite_backup``, ``restore_drill``, ``platform_alerts``,
    #: ``pnl_agreement``, ``ingest_funds``, ``ingest_fx``, ``estimates_refresh``,
    #: ``slo_report``, ``notification_digest``, ``sample_check``, ``record_timestamps``,
    #: ``record_updates``, ``exchange_checks``, ``stream_final``, ``data_plan_reminders``,
    #: ``trial_reruns``, ``plans``, ``futures_roll``).
    action: str
    trigger: TriggerConfig
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    #: Alert when no successful (or skipped) run exists this many minutes
    #: after the scheduled time. None disables the watchdog for the job.
    deadline_minutes: int | None = Field(default=None, gt=0)
    #: Overrides ``[scheduler].catch_up`` for this job.
    catch_up: CatchUpPolicy | None = None
    #: Tries after a failed one, waiting ``[scheduler].retry_backoff_seconds``
    #: between them, only while the job can still finish before its deadline
    #: (REQ-OPS-SCHED-18). Only for idempotent jobs: a retry runs the action
    #: again from the start. One alert, after the last try.
    retries: int = Field(default=0, ge=0, le=10)
    #: A data provider that does not answer is asked again past ``retries``,
    #: until the deadline. Needs a deadline.
    retry_outages: bool = False
    #: Start a run again that ended with the app or the computer, once it is
    #: back (REQ-OPS-SCHED-24). Only for a job that may run twice for the same
    #: day. Unset: a job with ``retries`` and the actions in
    #: :data:`REPEATABLE_ACTIONS`. Any other cut off run is reported.
    repeat_interrupted: bool | None = None
    #: Skip a run that could only start this many minutes after its time: the
    #: PC slept, or the lane was busy (REQ-OPS-SCHED-25). Unset: a late run
    #: is still worth having.
    late_grace_minutes: float | None = Field(default=None, gt=0)
    #: Dead-man ping URL (healthchecks.io style). URLs embed a token, so
    #: prefer ``ping_url_env`` and keep the URL in ``.env``.
    ping_url: SecretStr | None = None
    ping_url_env: str | None = None
    #: The job's own time limit in minutes. The scheduler uses the shorter
    #: of this and ``[scheduler].job_timeout_minutes`` (REQ-OPS-SCHED-19).
    timeout_minutes: float | None = Field(default=None, gt=0)
    #: The scheduler lane: ``trading`` or ``general``. Unset means
    #: ``trading`` for the actions in ``[scheduler].trading_actions``.
    lane: SchedulerLane | None = None


def default_jobs() -> list[JobConfig]:
    """The daily loop on the NYSE calendar: refresh stored universes and
    fill their recent bars, ingest metadata (splits, dividends) and prices,
    check price alerts, tick, report after the close; health
    every four hours; a backup every night, its encrypted copy off the
    machine at 05:45 and a restore drill once a month (both skip while
    ``[backup.offsite]`` is off); due broker syncs every 5 minutes.
    ``universes_refresh`` skips while no universe is stored. The IB Gateway
    jobs (``broker_health`` every 5 minutes, ``ibkr_reauth_reminder`` on
    Sunday at 18:00 New York time, and the reconciliation checks
    ``live_sod_check`` an hour before the open and ``live_eod_check`` 15
    minutes after the close, and ``ingest_borrow`` 35 minutes after the
    close) skip while no gateway is configured.
    ``model_retrain`` refits the strategies that learn from data every
    Saturday into candidate versions, and skips when there are none.
    ``lab_verify`` reruns every active strategy's lab result from its stored
    manifest on Sunday and alerts when a restatement moved one beyond
    ``[lab.verify] tolerance``; it skips while none is active.
    ``ideas_recheck`` (Sunday 09:00 UTC) runs each built-in idea not checked
    for 30 days on current data, so each is checked about once a month,
    and skips while no idea has a stored result.
    ``live_submit`` (open minus 20 minutes) sends approved order tickets and
    skips while none is open. ``crypto_live_submit`` (00:10 UTC every day),
    ``crypto_live_submit_recheck`` (00:45) and ``crypto_live_submit_last_check``
    (01:45) send the coin tickets in their own window, and ``crypto_reconcile``
    (00:20 UTC every day) reconciles the real-money portfolios that hold
    coins, weekends and holidays included. ``live_submit_recheck`` (open minus 12) and
    ``live_submit_last_check`` (open minus 5) check the held ones again. ``live_stops`` (open plus 30 minutes) places
    the protective stops of the entries that just filled, and skips while no
    live book turns stops on. ``stop_watch`` (every 5 minutes) alerts the
    owner of a real-money entry with no confirmed stop an hour after its
    fill, and skips while no portfolio trades real money. ``options_live`` (close plus 55 minutes) and
    ``options_expiry_watch`` (close minus 60 minutes) handle live options
    and skip while no portfolio trades them.
    ``live_gate_days`` (close plus 75 minutes)
    records the live stages' gate metrics and skips while no portfolio is
    past ``sim_paper``. ``engine_start`` (open minus 15 minutes) and
    ``engine_stop`` (close plus 10 minutes) run the intraday engine process
    and skip while ``[engine] enabled = false``. ``live_margin`` (every 30
    minutes) reads the margin cushion of each margin account and skips
    while there is none (the default). ``briefing_pre_open`` (open minus 45
    minutes) and ``briefing_post_close`` (close plus 100 minutes) send the
    research-only briefings and skip while ``[assistant.briefings]`` is off.
    ``algo_slices`` (every 5 minutes) sends the due child slices of TWAP and
    VWAP parents at a broker that does not run them, and skips while no
    parent is working. ``halt_cancels`` (every 2 minutes) sends the cancels
    the kill switch could not send while the gateway was down, and skips
    while none is pending. ``backfill_topup`` (03:30 UTC, off by default) tops
    up the backfilled lake through the API's lake writer. ``backfill_refresh``
    (04:15 UTC, off by default) starts a finished backfill inside the app
    again, so it fetches what is due.
    ``speed_check`` (Sunday 07:00 UTC, off by default) times bar reads on a
    read-only snapshot of the full lake and records them.
    ``options_chain_snapshot`` (close plus 70 minutes, off by default)
    stores the end-of-day option chains of every held and watched
    underlying and those the running options strategies need.
    ``options_strategies`` (close plus 110 minutes) runs one day of every
    options strategy, on paper or as tickets, and skips while none runs.
    ``notification_digest`` (every 15 minutes) sends the daily summaries
    whose local time has passed.
    ``lab_stalls`` (every 10 minutes) alerts the owner and the admins of a
    lab job with no progress for 30 minutes, once per job.
    ``strategy_reviews`` (08:15 UTC) alerts the admins of approved
    strategies due for their periodic review, once per due date.
    ``pnl_agreement`` (05:15 UTC) compares each book's realised P&L of the
    year in the journal and in tax and alerts the admins on a difference.
    ``ingest_funds`` (Saturday 04:30 UTC) refreshes the holdings list of
    every fund held in any portfolio, so look-through never rests on an old
    list. It skips on the free EODHD plan, which has no lists.
    ``stream_final`` (04:15 UTC) fetches the vendor's final minutes for the
    days the live stream wrote and skips while live prices are off or have
    no data key.
    ``ingest_fx`` (02:30 UTC) loads the exchange rates every portfolio's
    base currency and holdings need. It does nothing while no holding is in
    another currency.
    ``estimates_refresh`` (05:30 UTC) refreshes the analyst estimates of
    the index stocks not refreshed within a week, within a share of the
    day's vendor calls (REQ-LEAD-HIST-6). It skips on the free EODHD plan.
    ``slo_report`` (08:30 UTC) warns the admins of a spent error budget and
    sends the service level results once a week.
    ``controls_review`` (Monday 08:00 UTC) reminds the admins of the
    quarterly controls review once per quarter until it is signed off.
    ``platform_alerts`` (every 5 minutes) sends the platform monitor's
    warnings and a stale-backup warning to the admins once per episode, and
    skips while no monitor token is set.
    ``data_plan_reminders`` (08:20 UTC) tells the admins 30, 7 and 1 days
    before a data plan's recorded end date, once per mark.
    ``futures_roll`` (close plus 50 minutes) marks each paper futures book
    and rolls what is due, and skips while there is none."""
    return [
        JobConfig(
            name="universes_refresh",
            action="universes_refresh",
            trigger=SessionTriggerConfig(offset_minutes=20),
            retries=3,
        ),
        # Splits and dividends for the tick (TO-05), from EODHD on a paid
        # plan and from Yahoo otherwise; params.source picks one by name.
        JobConfig(
            name="ingest_metadata",
            action="ingest_metadata",
            trigger=SessionTriggerConfig(offset_minutes=25),
            retries=3,
            # Prices and the tick wait for it on the trading lane: it stops
            # retrying past the deadline, and a hung source lets go.
            deadline_minutes=60,
            timeout_minutes=60,
        ),
        JobConfig(
            name="ingest_prices",
            action="ingest_prices",
            trigger=SessionTriggerConfig(offset_minutes=30),
            deadline_minutes=60,
            ping_url_env="HC_PING_INGEST",
            retries=3,
            # the tick needs these prices, and three retries cover minutes
            retry_outages=True,
        ),
        # IBKR's short stock files into borrow_rates, the fee a short book
        # at IBKR pays (roadmap 19.14). Skips while no gateway is set.
        JobConfig(
            name="ingest_borrow",
            action="ingest_borrow",
            trigger=SessionTriggerConfig(offset_minutes=35),
        ),
        # Price alerts on the closes the ingest just stored (roadmap 20.2).
        JobConfig(
            name="price_alerts",
            action="price_alerts",
            trigger=SessionTriggerConfig(offset_minutes=40),
            timeout_minutes=10,  # the tick waits for it on the trading lane
        ),
        # The same rules on the latest 1m bars while streaming is on
        # (REQ-NOTIF-PRICE-12, owner NOTIF6). Skips while [streaming] is off.
        JobConfig(
            name="price_alerts_intraday",
            action="price_alerts",
            params={"intraday": True},
            trigger=IntervalTriggerConfig(every_minutes=1),
            catch_up="none",
        ),
        # Saved screens with an alert, on the same closes (roadmap 23.17).
        JobConfig(
            name="screen_alerts",
            action="screen_alerts",
            trigger=SessionTriggerConfig(offset_minutes=42),
        ),
        # Regular investing plans on the same closes: deposits, buys and
        # reminders of the day, before the trading run invests a strategy
        # plan's money (REQ-LEAD-PLAN-2).
        JobConfig(
            name="plans",
            action="plans",
            trigger=SessionTriggerConfig(offset_minutes=43),
            timeout_minutes=10,  # the tick waits for it on the trading lane
        ),
        # The second-source price check on the closes the ingest stored,
        # before the tick reads its holds (roadmap 23.6). Skips while
        # [production.price_check] enabled = false.
        JobConfig(
            name="price_check",
            action="price_check",
            trigger=SessionTriggerConfig(offset_minutes=42),
            timeout_minutes=20,  # the tick waits for it on the trading lane
        ),
        JobConfig(
            name="tick",
            action="tick",
            trigger=SessionTriggerConfig(offset_minutes=45),
            deadline_minutes=60,
            ping_url_env="HC_PING_TICK",
        ),
        # REQ-LEAD-FUT-4: paper futures are marked on the day's closes and
        # rolled before their last safe day. A failed roll tells the owner
        # the same day. Skips while no portfolio has a futures book.
        JobConfig(
            name="futures_roll",
            action="futures_roll",
            trigger=SessionTriggerConfig(offset_minutes=50),
        ),
        JobConfig(
            name="report",
            action="report",
            trigger=SessionTriggerConfig(offset_minutes=90),
        ),
        JobConfig(
            name="health",
            action="health",
            trigger=IntervalTriggerConfig(every_minutes=240),
            ping_url_env="HC_PING_HEALTH",
        ),
        JobConfig(
            name="backup",
            action="backup",
            trigger=DailyTriggerConfig(at=time(5, 0)),
            deadline_minutes=120,
        ),
        # REQ-OPS-BAK-13 and BAK-17: the encrypted copy off the machine after
        # the nightly backup (skipped while [backup.offsite] is off), and the
        # restore drill (monthly, checked weekly), from the bucket or else
        # from the newest local backup (REQ-OPS-BAK-12).
        JobConfig(
            name="offsite_backup",
            action="offsite_backup",
            trigger=DailyTriggerConfig(at=time(5, 45)),
            deadline_minutes=240,
        ),
        # REQ-LEAD-HIST-13: a random sample of stored history against a
        # second source once a month (checked weekly, skipped while
        # [production.sample_check] is off).
        JobConfig(
            name="sample_check",
            action="sample_check",
            trigger=DailyTriggerConfig(at=time(7, 30), weekdays=[6]),
        ),
        # REQ-LEAD-GAP-9: each strategy on trial rerun over its days on
        # trial, once a week while no market is open.
        JobConfig(
            name="trial_reruns",
            action="trial_reruns",
            trigger=DailyTriggerConfig(at=time(9, 0), weekdays=[5]),
        ),
        JobConfig(
            name="restore_drill",
            action="restore_drill",
            trigger=DailyTriggerConfig(at=time(6, 30), weekdays=[6]),
        ),
        JobConfig(
            name="connections_sync",
            action="connections_sync",
            # only what is due, and more often than the shortest interval
            # (``market_hours_sync_minutes``): a sync that just missed a run
            # must not read as stale before the next one
            trigger=IntervalTriggerConfig(every_minutes=5),
        ),
        # REQ-LEAD-SEAL-4: the newest sealed entry of each record whose owner
        # turned outside timestamps on gets a timestamp from a service
        # Stonks does not control. Its own job, never the trading run, so a
        # slow service holds nothing back. Skips while no record has it on.
        JobConfig(
            name="record_timestamps",
            action="record_timestamps",
            trigger=IntervalTriggerConfig(every_minutes=60),
            catch_up="none",
        ),
        # REQ-LEAD-PUB-7: each public record is written again once after each
        # month end, whatever its result. Daily, so a failed try or a day
        # with the computer off is made good on the next one. Does nothing
        # while no record is public.
        JobConfig(
            name="record_updates",
            action="record_updates",
            trigger=DailyTriggerConfig(at=time(6, 0)),
        ),
        # REQ-LEAD-COIN-7 and -9: four times a day, what each connected crypto
        # exchange key may do and whether the exchange is still in the EU
        # register. Six hours apart, so a failed pass or two never makes a
        # reading older than a day. Skips while no exchange is connected.
        JobConfig(
            name="exchange_checks",
            action="exchange_checks",
            trigger=IntervalTriggerConfig(every_minutes=360),
            catch_up="latest",
        ),
        JobConfig(
            name="broker_health",
            action="broker_health",
            trigger=IntervalTriggerConfig(every_minutes=5),
            catch_up="none",
        ),
        # Open sign-up: purge unconfirmed accounts, expire data exports,
        # prune rate-limit rows and spent links (docs/signup.md).
        JobConfig(
            name="account_cleanup",
            action="account_cleanup",
            trigger=DailyTriggerConfig(at=time(4, 30)),
        ),
        # How long each kind of record is kept (docs/retention.md): prune old
        # logs, quarantined bars and ingest rows; warn, then erase, dormant
        # accounts. The audit log, trades and bars are never pruned.
        JobConfig(
            name="retention",
            action="retention",
            trigger=DailyTriggerConfig(at=time(4, 45)),
        ),
        # Old jobs (30 days), idempotency answers, token expiry notices.
        JobConfig(
            name="api_housekeeping",
            action="api_housekeeping",
            trigger=DailyTriggerConfig(at=time(4, 45)),
        ),
        # Daily summaries at each person's own local time (REQ-NOTIF-PREF-12).
        # A late run sends what an earlier one missed, so none is caught up.
        JobConfig(
            name="notification_digest",
            action="notification_digest",
            trigger=IntervalTriggerConfig(every_minutes=15),
            catch_up="none",
        ),
        # Roadmap 22.6: candidates only, a swap stays a governed human action.
        JobConfig(
            name="model_retrain",
            action="model_retrain",
            trigger=DailyTriggerConfig(at=time(6, 0), weekdays=[5]),
        ),
        # Roadmap 23.9: did vendor restatements move a registered result?
        JobConfig(
            name="lab_verify",
            action="lab_verify",
            trigger=DailyTriggerConfig(at=time(7, 0), weekdays=[6]),
        ),
        # REQ-LEAD-IDEA-3: weekly, so an idea that could not run is tried
        # again soon. Each idea is due 30 days after its last check.
        JobConfig(
            name="ideas_recheck",
            action="ideas_recheck",
            trigger=DailyTriggerConfig(at=time(9, 0), weekdays=[6]),
        ),
        JobConfig(
            name="ibkr_reauth_reminder",
            action="ibkr_reauth_reminder",
            trigger=DailyTriggerConfig(at=time(18, 0), timezone="America/New_York", weekdays=[6]),
            catch_up="none",
        ),
        # Reconciliation of every live portfolio against its broker (roadmap
        # 19.5): start of day before the submit window, end of day before
        # the tick decides.
        JobConfig(
            name="live_sod_check",
            action="live_reconcile",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=-60),
            params={"kind": "sod"},
            catch_up="none",
        ),
        JobConfig(
            name="live_eod_check",
            action="live_reconcile",
            trigger=SessionTriggerConfig(offset_minutes=15),
            params={"kind": "eod"},
            catch_up="none",
        ),
        # Earnings, dividend and economic calendars, then the upcoming-event
        # notifications (roadmap 20.7). Needs a paid EODHD plan.
        JobConfig(
            name="calendars_refresh",
            action="calendars_refresh",
            trigger=DailyTriggerConfig(at=time(6, 0)),
            retries=3,
        ),
        # Approved order tickets go out in the window before the open
        # (roadmap 19.8). A missed window is never caught up: unsent
        # tickets expire and the next tick decides afresh.
        JobConfig(
            name="live_submit",
            action="live_submit",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=-20),
            catch_up="none",
        ),
        # Live coin tickets go out after the 00:00 UTC close on all seven
        # days, holidays included (REQ-LEAD-COIN-2), inside the window of
        # [production.live.submit.crypto]: one send and two rechecks. Each
        # skips while no ticket is open, and a stock ticket is never due then.
        JobConfig(
            name="crypto_live_submit",
            action="live_submit",
            trigger=DailyTriggerConfig(at=time(0, 10)),
            catch_up="none",
        ),
        JobConfig(
            name="crypto_live_submit_recheck",
            action="live_submit",
            trigger=DailyTriggerConfig(at=time(0, 45)),
            catch_up="none",
        ),
        JobConfig(
            name="crypto_live_submit_last_check",
            action="live_submit",
            trigger=DailyTriggerConfig(at=time(1, 45)),
            catch_up="none",
        ),
        # Every real-money portfolio that holds coins is reconciled every
        # day, weekends and holidays included (REQ-LEAD-COIN-4). Skips
        # while none holds a coin.
        JobConfig(
            name="crypto_reconcile",
            action="live_reconcile",
            trigger=DailyTriggerConfig(at=time(0, 20)),
            params={"kind": "adhoc", "only_live_coins": True},
            catch_up="none",
        ),
        # A ticket the first run held (the price gapped, no quote, a halt, the
        # broker did not answer) is checked again twice before it expires
        # (REQ-EXEC-TKT-8). Both skip while no ticket is open.
        JobConfig(
            name="live_submit_recheck",
            action="live_submit",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=-12),
            catch_up="none",
        ),
        JobConfig(
            name="live_submit_last_check",
            action="live_submit",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=-5),
            catch_up="none",
        ),
        # A ticket of a European listing leads up to its own exchange's open
        # (REQ-LEAD-START-5). Xetra, London, Euronext and the other main
        # European exchanges open at the same moment, so these two cover
        # them. Both skip while no ticket is open, and the New York tickets
        # are not due yet at this hour.
        JobConfig(
            name="live_submit_europe",
            action="live_submit",
            trigger=SessionTriggerConfig(calendar="XETR", anchor="open", offset_minutes=-20),
            catch_up="none",
        ),
        JobConfig(
            name="live_submit_europe_last_check",
            action="live_submit",
            trigger=SessionTriggerConfig(calendar="XETR", anchor="open", offset_minutes=-5),
            catch_up="none",
        ),
        # Protective stops for the entries the opening auction filled
        # (roadmap 19.10). Skips while no live book turns stops on. A
        # missed run waits for the evening tick, which syncs stops too.
        JobConfig(
            name="live_stops",
            action="live_stops",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=30),
            catch_up="none",
        ),
        # A filled real-money entry with no confirmed stop an hour after its
        # fill alerts its owner once (REQ-EXEC-DOWN-4). Reads the ledger
        # and the stock splits. Skips while no portfolio trades real money.
        JobConfig(
            name="stop_watch",
            action="stop_watch",
            trigger=IntervalTriggerConfig(every_minutes=5),
            catch_up="none",
        ),
        # Live options (roadmap 17.8), both skip while no portfolio
        # trades them: after the tick, expiry closes and rolls as held
        # tickets; on expiry days an hour before the close, an alert for a
        # short option still in the money. Never caught up late.
        JobConfig(
            name="options_live",
            action="options_live",
            trigger=SessionTriggerConfig(offset_minutes=55),
            params={"phase": "plan"},
            catch_up="none",
        ),
        JobConfig(
            name="options_expiry_watch",
            action="options_live",
            trigger=SessionTriggerConfig(offset_minutes=-60),
            params={"phase": "watch"},
            catch_up="none",
        ),
        # REQ-LEAD-OPT-1: one day of every running options strategy, after
        # the day's option chains are stored (options_chain_snapshot). A
        # missed evening is caught up the same night, before the next open.
        # Skips while no strategy runs.
        JobConfig(
            name="options_strategies",
            action="options_strategies",
            trigger=SessionTriggerConfig(offset_minutes=110),
            catch_up="latest",
        ),
        # Chats past Recently deleted or past retention (agentic chat 6.10).
        JobConfig(
            name="assistant_purge",
            action="assistant_purge",
            trigger=DailyTriggerConfig(at=time(4, 30)),
            catch_up="none",
        ),
        # Research-only briefings (roadmap 23.8), both skip while
        # [assistant.briefings] enabled = false. Never caught up late.
        JobConfig(
            name="briefing_pre_open",
            action="briefings",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=-45),
            params={"kind": "pre_open"},
            catch_up="none",
            late_grace_minutes=45,  # until the open
        ),
        JobConfig(
            name="briefing_post_close",
            action="briefings",
            trigger=SessionTriggerConfig(offset_minutes=100),
            params={"kind": "post_close"},
            catch_up="none",
            late_grace_minutes=240,
        ),
        # The live stages' gate metrics for the session, after the tick
        # wrote its snapshots (roadmap 19.9). A dirty week only alerts.
        JobConfig(
            name="live_gate_days",
            action="live_gate_days",
            trigger=SessionTriggerConfig(offset_minutes=75),
        ),
        # The margin cushion of every margin account (roadmap 19.13), with
        # an alert when it is thin. Skips while no margin profile exists.
        # Child slices of execution algos Stonks works itself (roadmap
        # 23.16). Skips while no parent order is working.
        JobConfig(
            name="algo_slices",
            action="algo_slices",
            trigger=IntervalTriggerConfig(every_minutes=5),
            catch_up="none",
        ),
        # Cancels the kill switch could not send while the gateway was
        # down, sent when it answers again (REQ-EXEC-HALT-10). Skips while
        # none is pending.
        JobConfig(
            name="halt_cancels",
            action="halt_cancels",
            trigger=IntervalTriggerConfig(every_minutes=2),
            catch_up="none",
        ),
        JobConfig(
            name="live_margin",
            action="live_margin",
            trigger=IntervalTriggerConfig(every_minutes=30),
            catch_up="none",
        ),
        # The intraday engine process (roadmap 21.2.5). Both skip while
        # [engine] is off. A missed start is not caught up, nor is one the
        # PC slept through: it would join a session already under way.
        JobConfig(
            name="engine_start",
            action="engine_start",
            trigger=SessionTriggerConfig(anchor="open", offset_minutes=-15),
            catch_up="none",
            late_grace_minutes=15,  # until the open
        ),
        JobConfig(
            name="engine_stop",
            action="engine_stop",
            trigger=SessionTriggerConfig(offset_minutes=10),
        ),
        # The quarterly controls review (PORT8): a reminder to the admins each
        # Monday morning until the quarter is signed off, sent once per quarter.
        JobConfig(
            name="controls_review",
            action="controls_review",
            trigger=DailyTriggerConfig(at=time(8, 0), weekdays=[0]),
            catch_up="none",
        ),
        # REQ-DATA-LOSS-5: the data plan's end date, 30, 7 and 1 days ahead.
        JobConfig(
            name="data_plan_reminders",
            action="data_plan_reminders",
            trigger=DailyTriggerConfig(at=time(8, 20)),
        ),
        # LAB1: a lab job with no progress for 30 minutes alerts its owner
        # and the admins once. Nothing stops it.
        JobConfig(
            name="lab_stalls",
            action="lab_stalls",
            trigger=IntervalTriggerConfig(every_minutes=10),
            catch_up="none",
        ),
        # Containers plan 5: the platform monitor's warnings (RAM, disk,
        # GPU, log errors, clock drift) and a stale backup, to the admins
        # once per episode. Critical alerts go out from the status page.
        JobConfig(
            name="platform_alerts",
            action="platform_alerts",
            trigger=IntervalTriggerConfig(every_minutes=5),
            catch_up="none",
        ),
        # STRAT5: approved strategies due for their 90-day review alert the
        # admins once per due date. Trading goes on.
        JobConfig(
            name="strategy_reviews",
            action="strategy_reviews",
            trigger=DailyTriggerConfig(at=time(8, 15)),
            catch_up="none",
        ),
        # REQ-BOOKS-PNL-16: realised P&L in the journal and in tax (before
        # wash sales) agree to the cent; a difference alerts the admins.
        JobConfig(
            name="pnl_agreement",
            action="pnl_agreement",
            trigger=DailyTriggerConfig(at=time(5, 15)),
            catch_up="none",
        ),
        # REQ-BOOKS-LT-8: the holdings list of every held fund, once a week.
        # Funds publish monthly or quarterly, and a list is stale at 120 days.
        JobConfig(
            name="ingest_funds",
            action="ingest_funds",
            trigger=DailyTriggerConfig(at=time(4, 30), weekdays=[5]),
            params={"source": "eodhd"},
            retries=3,
        ),
        # REQ-LEAD-LIVE-11: the vendor's minutes are final 2 to 3 hours
        # after the US after-hours session, which ends at 01:00 UTC at the
        # latest. A streamed bar saw a part of the market only.
        JobConfig(
            name="stream_final",
            action="stream_final",
            trigger=DailyTriggerConfig(at=time(4, 15)),
            catch_up="latest",
            retries=3,
        ),
        # REQ-BOOKS-FX-6: the exchange rates the portfolios need, after the
        # currency day closed (22:00 UTC) and before the pnl_agreement job.
        JobConfig(
            name="ingest_fx",
            action="ingest_fx",
            trigger=DailyTriggerConfig(at=time(2, 30)),
            params={"source": "eodhd"},
            retries=3,
        ),
        # REQ-LEAD-HIST-6: estimates are point in time only from the day they
        # are stored, so every index stock is asked again at least weekly.
        JobConfig(
            name="estimates_refresh",
            action="estimates_refresh",
            trigger=DailyTriggerConfig(at=time(5, 30)),
            params={"source": "eodhd"},
            retries=3,
        ),
        # REQ-QUAL-OBS-8: the service levels, once a week, and a warning the
        # day a quarter's error budget is spent. It never blocks anything.
        JobConfig(
            name="slo_report",
            action="slo_report",
            trigger=DailyTriggerConfig(at=time(8, 30)),
            catch_up="none",
        ),
        # The finished EODHD backfill's lake kept current: yesterday's bars
        # for every stored ticker by one bulk call per exchange, through the
        # API's single lake writer. Off until the switch to that lake
        # (docs/runbooks/switch-lake.md); needs the All-in-one plan.
        JobConfig(
            name="backfill_topup",
            action="backfill_topup",
            trigger=DailyTriggerConfig(at=time(3, 30)),
            params={"phases": ["daily_topup"], "max_calls": 20_000},
            enabled=False,
        ),
        # The parts of a finished backfill that are due for a new fetch
        # (docs/backfill.md, "Keeping it current"), by the backfill inside
        # the app. Off: it spends the vendor's daily allowance, so an admin
        # turns it on under Schedule. Needs the All-in-one plan.
        JobConfig(
            name="backfill_refresh",
            action="backfill_refresh",
            trigger=DailyTriggerConfig(at=time(4, 15)),
            catch_up="none",
            enabled=False,
        ),
        # REQ-OPS-PERF-13: bar reads timed on a read-only snapshot of the full
        # lake, recorded next to it (docs/capacity.md "Weekly speed check").
        # Off until an admin turns it on under Schedule (owner decision of
        # 2026-12-21): the snapshot copies the small tables of the lake.
        JobConfig(
            name="speed_check",
            action="speed_check",
            trigger=DailyTriggerConfig(at=time(7, 0), weekdays=[6]),
            params={"tickers": 50},
            catch_up="none",
            enabled=False,
        ),
        # End-of-day option chains of every held and watched underlying,
        # collected forward only (owner decisions ADV2 and ADV3), through the
        # API's single lake writer. Off until the EODHD options data
        # subscription is in place; an admin turns it on under Schedule.
        JobConfig(
            name="options_chain_snapshot",
            action="options_chain_snapshot",
            trigger=SessionTriggerConfig(offset_minutes=70),
            enabled=False,
        ),
    ]


class SchedulerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Where jobs run. ``auto``: ``api`` when an API URL is configured
    #: (``api_url`` or ``STONKS_API_URL``), else ``local``. ``in_process``
    #: is what ``stonks serve`` uses when it hosts the scheduler itself.
    backend: SchedulerBackend = "auto"
    #: The running API (``api`` backend); ``STONKS_API_URL`` overrides it.
    #: The token is ``STONKS_API_TOKEN``, the one ``stonks serve`` uses.
    api_url: str | None = None
    #: Plain-http hosts the token may be sent to (e.g. ``["api"]`` on a
    #: private Compose network). https and loopback are always allowed.
    api_trusted_hosts: list[str] = Field(default_factory=list)
    api_timeout_seconds: float = Field(default=30.0, gt=0)
    #: How often a job started through the API or the JobRunner is polled.
    job_poll_seconds: float = Field(default=2.0, gt=0)
    #: The longest any scheduled job may run. Past it the run is recorded
    #: failed and timed out, an alert goes out and the lane moves on to the
    #: next job. A job may set a shorter ``timeout_minutes`` of its own.
    job_timeout_minutes: float = Field(default=180.0, gt=0)
    #: Actions that run on the ``trading`` lane, a scheduler thread that
    #: research and maintenance jobs never share (REQ-OPS-SCHED-20).
    trading_actions: list[str] = Field(default_factory=lambda: list(DEFAULT_TRADING_ACTIONS))
    #: What to do with fires missed while the scheduler was down:
    #: ``none`` skips them, ``latest`` runs only the most recent one per
    #: job, ``all`` runs up to ``max_catch_up_runs`` of the most recent.
    catch_up: CatchUpPolicy = "latest"
    max_catch_up_runs: int = Field(default=3, ge=1)
    #: Fires older than this are never caught up.
    catch_up_window_hours: float = Field(default=72.0, gt=0)
    #: Longest sleep between wake-ups (the loop also wakes at each fire).
    poll_seconds: float = Field(default=60.0, gt=0)
    #: Waits between the tries of a job with ``retries`` (REQ-OPS-SCHED-18):
    #: the n-th retry waits the n-th value, the last value repeats.
    retry_backoff_seconds: list[float] = Field(
        default_factory=lambda: [30.0, 120.0, 300.0], min_length=1
    )
    #: How often the deadline watchdog checks for missed runs.
    watchdog_seconds: float = Field(default=60.0, gt=0)
    #: Single-instance lock file; default ``scheduler.lock`` next to the state DB.
    lock_path: Path | None = None
    ping_timeout_seconds: float = Field(default=5.0, gt=0)
    #: The scheduler's own dead-man ping (REQ-OPS-HLT-10): while it runs it
    #: calls this healthchecks.io-style URL every ``alive_ping_minutes``, so
    #: an outside monitor notices a machine that is off, asleep or crashed.
    #: The URL embeds a token: keep it in ``.env`` under ``alive_ping_url_env``.
    alive_ping_url: SecretStr | None = None
    alive_ping_url_env: str | None = "HC_PING_SCHEDULER"
    alive_ping_minutes: float = Field(default=5.0, gt=0, le=30)
    #: Run the notification ``DeliveryWorker`` on its own thread next to
    #: the scheduler (standalone or inside ``stonks serve``).
    deliver_notifications: bool = True
    #: Sleep between delivery passes that found nothing to send.
    delivery_interval_seconds: float = Field(default=5.0, gt=0)
    jobs: list[JobConfig] = Field(default_factory=default_jobs)

    @model_validator(mode="after")
    def _positive_backoff(self) -> SchedulerConfig:
        if any(s <= 0 for s in self.retry_backoff_seconds):
            raise ValueError("retry_backoff_seconds must all be above 0")
        return self

    @model_validator(mode="after")
    def _unique_names(self) -> SchedulerConfig:
        names = [j.name for j in self.jobs]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"duplicate scheduler job names: {dupes}")
        return self


API_URL_ENV = "STONKS_API_URL"
API_TOKEN_ENV = "STONKS_API_TOKEN"


def resolved_api_url(config: SchedulerConfig, env: Mapping[str, str]) -> str | None:
    return env.get(API_URL_ENV) or config.api_url


def alive_ping_url(config: SchedulerConfig, env: Mapping[str, str] | None = None) -> str | None:
    """Where the scheduler's own dead-man ping goes, or ``None`` when no
    outside check is set up."""
    if config.alive_ping_url is not None:
        return config.alive_ping_url.get_secret_value().strip() or None
    if not config.alive_ping_url_env:
        return None
    values = os.environ if env is None else env
    return values.get(config.alive_ping_url_env, "").strip() or None


def resolve_backend(config: SchedulerConfig, env: Mapping[str, str]) -> ResolvedBackend:
    if config.backend != "auto":
        return config.backend
    return "api" if resolved_api_url(config, env) else "local"


def minutes_after_close(config: SchedulerConfig, action: str) -> int | None:
    """How long after the session close the first enabled ``action`` job
    runs, or ``None`` when no such job follows the close."""
    for job in config.jobs:
        trigger = job.trigger
        if (
            job.enabled
            and job.action == action
            and isinstance(trigger, SessionTriggerConfig)
            and trigger.anchor == "close"
        ):
            return trigger.offset_minutes
    return None


def scheduler_config_from(settings: object, config_path: Path | None = None) -> SchedulerConfig:
    """``settings.scheduler``; for a settings object without it, the
    ``[scheduler]`` table of the TOML config (default when absent)."""
    existing = getattr(settings, "scheduler", None)
    if isinstance(existing, SchedulerConfig):
        return existing
    from stonks.config import resolve_default_config_path

    path = Path(config_path or resolve_default_config_path())
    if not path.exists():
        return SchedulerConfig()
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return SchedulerConfig(**data.get("scheduler", {}))

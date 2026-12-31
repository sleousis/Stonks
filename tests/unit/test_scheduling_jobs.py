"""Scheduler config and job specs (roadmap 12.2)."""

from __future__ import annotations

from datetime import time, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from stonks.scheduling.api_backend import API_ACTIONS
from stonks.scheduling.calendar import UnknownCalendarError
from stonks.scheduling.config import (
    DailyTriggerConfig,
    JobConfig,
    SchedulerConfig,
    SessionTriggerConfig,
    scheduler_config_from,
)
from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
from stonks.scheduling.jobs import JobOutcome, UnknownActionError, build_job_specs
from stonks.scheduling.local import LOCAL_ACTIONS, LocalExecutor, register_action
from stonks.scheduling.triggers import DailyTrigger, IntervalTrigger, SessionTrigger

BUILTIN = {
    "ingest_prices",
    "ingest_metadata",
    "tick",
    "health",
    "report",
    "universes_refresh",
    "price_alerts",
    "screen_alerts",
    "plans",
    "calendars_refresh",
    "price_check",
}


def test_default_jobs_build():
    specs = build_job_specs(SchedulerConfig(), env={})
    by_name = {s.name: s for s in specs}
    assert set(by_name) == {
        "ingest_prices",
        "tick",
        "report",
        "health",
        "backup",
        "connections_sync",
        "universes_refresh",
        "ingest_metadata",
        "price_alerts",
        "price_alerts_intraday",
        "screen_alerts",
        "plans",
        "broker_health",
        "ibkr_reauth_reminder",
        "live_sod_check",
        "live_eod_check",
        "calendars_refresh",
        "model_retrain",
        "lab_verify",
        "ideas_recheck",
        "live_submit",
        "live_submit_recheck",
        "live_submit_last_check",
        "live_submit_europe",
        "live_submit_europe_last_check",
        "record_timestamps",
        "record_updates",
        "crypto_live_submit",
        "crypto_live_submit_recheck",
        "crypto_live_submit_last_check",
        "crypto_reconcile",
        "live_stops",
        "stop_watch",
        "options_live",
        "options_expiry_watch",
        "options_strategies",
        "live_gate_days",
        "ingest_borrow",
        "ingest_fx",
        "engine_start",
        "engine_stop",
        "live_margin",
        "price_check",
        "briefing_pre_open",
        "briefing_post_close",
        "algo_slices",
        "halt_cancels",
        "assistant_purge",
        "controls_review",
        "data_plan_reminders",
        "futures_roll",
        "account_cleanup",
        "retention",
        "lab_stalls",
        "platform_alerts",
        "notification_digest",
        "strategy_reviews",
        "pnl_agreement",
        "ingest_funds",
        "estimates_refresh",
        "slo_report",
        "api_housekeeping",
        "offsite_backup",
        "restore_drill",
        "sample_check",
        "exchange_checks",
        "trial_reruns",
        "stream_final",
    }
    # REQ-LEAD-GAP-9: every strategy on trial is rerun once a week
    assert by_name["trial_reruns"].trigger == DailyTrigger(time(9, 0), weekdays=frozenset({5}))
    # REQ-LEAD-COIN-9: well inside the day a key reading counts for
    assert by_name["exchange_checks"].trigger == IntervalTrigger(timedelta(hours=6))
    # REQ-LEAD-HIST-13: checked each Sunday, run when a month has passed
    assert by_name["sample_check"].trigger == DailyTrigger(time(7, 30), weekdays=frozenset({6}))
    # REQ-LEAD-PUB-7: looked at each day, written once per month
    assert by_name["record_updates"].trigger == DailyTrigger(time(6, 0))
    tick = by_name["tick"]
    # 21.2.5: the engine runs from before the open to after the close
    start, stop = by_name["engine_start"], by_name["engine_stop"]
    assert start.trigger == SessionTrigger("XNYS", "open", timedelta(minutes=-15))
    assert start.catch_up == "none"
    assert stop.trigger == SessionTrigger("XNYS", "close", timedelta(minutes=10))
    # 19.8: approved tickets go out before the open, never caught up late
    submit = by_name["live_submit"]
    assert submit.trigger == SessionTrigger("XNYS", "open", timedelta(minutes=-20))
    assert submit.catch_up == "none"
    # REQ-EXEC-TKT-8: held tickets are checked again twice, inside the window
    for name, minutes in (("live_submit_recheck", -12), ("live_submit_last_check", -5)):
        again = by_name[name]
        assert again.action == "live_submit" and again.catch_up == "none" and again.retries == 0
        assert again.trigger == SessionTrigger("XNYS", "open", timedelta(minutes=minutes))
    # 19.10: protective stops follow the entries the opening auction filled
    stops = by_name["live_stops"]
    assert stops.trigger == SessionTrigger("XNYS", "open", timedelta(minutes=30))
    assert stops.catch_up == "none"
    # 23.16: child slices of Stonks-worked algos every few minutes, never caught up
    assert by_name["algo_slices"].catch_up == "none"
    # REQ-EXEC-HALT-10: the kill switch's queued cancels, retried every few minutes
    assert by_name["halt_cancels"].catch_up == "none"
    assert tick.trigger == SessionTrigger("XNYS", "close", timedelta(minutes=45))
    # 17.8: live options plan after the tick, and watch expiry before the close
    assert by_name["options_live"].trigger.offset > tick.trigger.offset
    # REQ-LEAD-OPT-1: after the evening's option chains are stored
    strategies = by_name["options_strategies"].trigger
    assert strategies.anchor == "close" and strategies.offset > timedelta(minutes=70)
    watch = by_name["options_expiry_watch"].trigger
    assert watch.anchor == "close" and watch.offset == timedelta(minutes=-60)
    # 19.9: gate metrics read the snapshots the tick wrote
    assert by_name["live_gate_days"].trigger.offset > tick.trigger.offset
    assert tick.deadline == timedelta(minutes=60)
    assert tick.catch_up == "latest"
    assert isinstance(by_name["health"].trigger, IntervalTrigger)
    # the tick runs after the ingest it depends on
    ingest_at = by_name["ingest_prices"].trigger.offset
    assert ingest_at < tick.trigger.offset
    # stored universes are refreshed and filled before the tick trades them
    assert by_name["universes_refresh"].trigger.offset < tick.trigger.offset
    # splits and dividends reach the lake before the tick applies them (TO-05)
    assert by_name["ingest_metadata"].trigger.offset < tick.trigger.offset
    # price alerts check the closes the ingest just stored (roadmap 20.2)
    assert ingest_at < by_name["price_alerts"].trigger.offset
    # screen alerts run the saved screens on the same closes (roadmap 23.17)
    assert ingest_at < by_name["screen_alerts"].trigger.offset < tick.trigger.offset
    # REQ-LEAD-PLAN-2: plans work the stored closes, before the tick invests
    # a strategy plan's money
    assert ingest_at < by_name["plans"].trigger.offset < tick.trigger.offset
    # 23.6: the price check reads the stored closes and runs before the tick
    check_at = by_name["price_check"].trigger.offset
    assert ingest_at < check_at < tick.trigger.offset
    # reconciliation (roadmap 19.5): before the open, and after the close
    # but before the tick decides
    sod = by_name["live_sod_check"].trigger
    assert sod.anchor == "open" and sod.offset == timedelta(minutes=-60)
    assert by_name["live_eod_check"].trigger.offset < tick.trigger.offset


@pytest.mark.parametrize("registry", [LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS])
def test_every_backend_runs_the_builtin_actions(registry):
    assert set(registry.names()) >= BUILTIN


def test_default_jobs_validate_against_every_backend():
    jobs = SchedulerConfig().jobs
    # a job that ships off (backfill_topup) builds no spec, but its action
    # must still exist on every backend so turning it on works anywhere
    expected = {job.name for job in jobs if job.enabled}
    for registry in (LOCAL_ACTIONS, API_ACTIONS, IN_PROCESS_ACTIONS):
        specs = build_job_specs(SchedulerConfig(), env={}, actions=registry.names())
        assert {s.name for s in specs} == expected
        assert {job.action for job in jobs} <= set(registry.names())


def test_duplicate_job_names_rejected():
    job = JobConfig(name="a", action="tick", trigger=SessionTriggerConfig())
    with pytest.raises(ValidationError, match="duplicate"):
        SchedulerConfig(jobs=[job, job])


def test_unknown_action_and_calendar_fail_fast():
    bad_action = JobConfig(name="a", action="nope", trigger=SessionTriggerConfig())
    with pytest.raises(UnknownActionError):
        build_job_specs(
            SchedulerConfig(jobs=[bad_action]), env={}, actions=LocalExecutor().actions()
        )
    bad_cal = JobConfig(name="a", action="tick", trigger=SessionTriggerConfig(calendar="ZZZZ"))
    with pytest.raises(UnknownCalendarError):
        build_job_specs(SchedulerConfig(jobs=[bad_cal]), env={})


def test_trigger_discriminator_and_overrides():
    cfg = SchedulerConfig(
        catch_up="all",
        jobs=[
            {
                "name": "crypto_tick",
                "action": "tick",
                "trigger": {"type": "daily", "at": "00:05", "timezone": "UTC"},
                "catch_up": "none",
            },
            {
                "name": "off",
                "action": "tick",
                "trigger": {"type": "interval", "every_minutes": 5},
                "enabled": False,
            },
            {"name": "h", "action": "health", "trigger": {"type": "interval", "every_minutes": 5}},
        ],
    )
    assert isinstance(cfg.jobs[0].trigger, DailyTriggerConfig)
    specs = build_job_specs(cfg, env={})
    assert [s.name for s in specs] == ["crypto_tick", "h"]
    assert specs[0].trigger == DailyTrigger(time(0, 5), tz="UTC")
    assert specs[0].catch_up == "none"
    assert specs[1].catch_up == "all"


def test_ping_url_from_env_or_config():
    jobs = [
        JobConfig(name="a", action="tick", trigger=SessionTriggerConfig(), ping_url_env="PING_A"),
        JobConfig(name="b", action="tick", trigger=SessionTriggerConfig(), ping_url="https://hc/b"),
        JobConfig(name="c", action="tick", trigger=SessionTriggerConfig(), ping_url_env="MISSING"),
    ]
    specs = build_job_specs(SchedulerConfig(jobs=jobs), env={"PING_A": "https://hc/a"})
    assert [s.ping_url for s in specs] == ["https://hc/a", "https://hc/b", None]


def test_ping_url_is_secret_in_repr():
    job = JobConfig(
        name="a", action="tick", trigger=SessionTriggerConfig(), ping_url="https://x/tok"
    )
    assert "tok" not in repr(job)


def test_register_custom_action():
    @register_action("noop_test")
    def _noop(ctx):
        return JobOutcome("succeeded")

    assert LOCAL_ACTIONS.get("noop_test") is _noop


def test_config_from_toml(tmp_path: Path):
    toml = tmp_path / "c.toml"
    toml.write_text(
        '[scheduler]\ncatch_up = "none"\n\n[[scheduler.jobs]]\nname = "t"\naction = "tick"\n'
        'trigger = { type = "session", calendar = "XLON", offset_minutes = 15 }\n',
        encoding="utf-8",
    )
    cfg = scheduler_config_from(object(), toml)
    assert cfg.catch_up == "none"
    assert [j.name for j in cfg.jobs] == ["t"]
    # absent file -> defaults; a Settings that has the field wins
    assert scheduler_config_from(object(), tmp_path / "missing.toml").catch_up == "latest"

    class _S:
        scheduler = SchedulerConfig(catch_up="all")

    assert scheduler_config_from(_S(), toml).catch_up == "all"


def test_extra_keys_forbidden():
    with pytest.raises(ValidationError):
        SchedulerConfig(catchup="none")


def _run_ctx(settings, **params):
    from datetime import UTC, date, datetime

    from stonks.notify import Notifier
    from stonks.scheduling.jobs import JobSpec, RunContext
    from stonks.scheduling.triggers import Fire

    class _Quiet(Notifier):
        def _send(self, n):  # pragma: no cover - never called here
            pass

    at = datetime(2026, 3, 23, 21, tzinfo=UTC)
    return RunContext(
        spec=JobSpec("tick", "tick", SessionTrigger("XNYS"), params=params),
        fire=Fire(at, date(2026, 3, 23), "2026-03-23"),
        run_id="srun_u",
        now=at,
        settings=settings,
        notifier=_Quiet(),
    )


def test_job_universe_resolves_a_universe_id_through_the_backend():
    from stonks.config import Settings
    from stonks.scheduling.jobs import job_universe

    settings = Settings()
    settings.production.universe = "sp500"
    calls = []

    def members(universe_id, day):
        calls.append((universe_id, day.isoformat()))
        return ["A.US", "B.US"]

    ctx = _run_ctx(settings)
    assert job_universe(ctx, members) == ["A.US", "B.US"]
    assert calls == [("sp500", "2026-03-23")]
    # without a resolver (or when it fails) there is nothing to trade
    assert job_universe(ctx) == []
    assert job_universe(ctx, lambda u, d: (_ for _ in ()).throw(KeyError(u))) == []
    # explicit tickers and lists work as before
    assert job_universe(_run_ctx(settings, tickers=["X.US"]), members) == ["X.US"]
    settings.production.universe = ["L.US"]
    assert job_universe(_run_ctx(settings), members) == ["L.US"]


def test_default_jobs_ping_their_dead_man_urls():
    from stonks.scheduling.config import SchedulerConfig

    by_name = {j.name: j for j in SchedulerConfig().jobs}
    assert by_name["ingest_prices"].ping_url_env == "HC_PING_INGEST"
    assert by_name["tick"].ping_url_env == "HC_PING_TICK"
    assert by_name["health"].ping_url_env == "HC_PING_HEALTH"


def test_idempotent_data_jobs_retry_three_times_by_default():
    """REQ-OPS-SCHED-18 (Owner OPS4): only the idempotent data jobs retry."""
    by_name = {s.name: s for s in build_job_specs(SchedulerConfig(), env={})}
    retrying = {name for name, spec in by_name.items() if spec.retries}
    assert retrying == {
        "ingest_prices",
        "ingest_funds",
        "estimates_refresh",
        "ingest_metadata",
        "calendars_refresh",
        "universes_refresh",
        "stream_final",
        "ingest_fx",
    }
    assert {by_name[n].retries for n in retrying} == {3}
    # Trading jobs never retry on their own: a late order is worse than none.
    assert by_name["tick"].retries == 0 and by_name["live_submit"].retries == 0


def test_retries_are_bounded_and_the_backoff_is_positive():
    with pytest.raises(ValidationError):
        JobConfig(name="x", action="ingest_prices", trigger=SessionTriggerConfig(), retries=11)
    with pytest.raises(ValidationError):
        SchedulerConfig(retry_backoff_seconds=[])
    with pytest.raises(ValidationError):
        SchedulerConfig(retry_backoff_seconds=[0])
    assert SchedulerConfig().retry_backoff_seconds == [30.0, 120.0, 300.0]


@pytest.mark.parametrize(
    ("key", "plan", "params", "source"),
    [
        (None, "all_in_one", {}, "yahoo"),
        ("k", "free", {}, "yahoo"),  # the free plan serves no splits or dividends
        ("k", "all_in_one", {}, "eodhd"),
        ("k", "all_in_one", {"source": "yahoo"}, "yahoo"),
        ("k", "free", {"source": "eodhd"}, "eodhd"),
    ],
)
def test_the_metadata_job_reads_a_source_that_serves_splits(key, plan, params, source):
    from stonks.config import Settings
    from stonks.scheduling.jobs import metadata_request

    settings = Settings()
    settings.sources.eodhd.api_key = key
    settings.ensure.plans = {"eodhd": plan}
    request = metadata_request(_run_ctx(settings, **params), ["AAPL.US"])
    assert request["source"] == source
    assert {"dividends", "splits"} <= set(request["parts"])
    # EODHD charges ten calls for the company's details, Yahoo none
    assert ("profile" in request["parts"]) == (source == "yahoo")


def test_the_shipped_metadata_job_names_no_source():
    [job] = [j for j in SchedulerConfig().jobs if j.name == "ingest_metadata"]
    assert "source" not in job.params

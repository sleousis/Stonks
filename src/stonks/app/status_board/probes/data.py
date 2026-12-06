"""Data: the market data vendor, the backfill, data freshness, the lake and
the daily ingest. Never a ticker, a call count or a quota number."""

from __future__ import annotations

import time
from datetime import timedelta

from stonks.app.status_board.probes._common import parse_time, weekday_seconds
from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe

#: Price ingests of the last hour, newest first, that the vendor rule reads.
_VENDOR_RUNS = 20


@status_probe("vendor", name="Market data vendor", group="data", order=20)
def vendor(env: ProbeEnv) -> ProbeResult:
    """Today's allowance from the vendor's own count (the backfill reads it)
    and the app's price ingests of the last hour. It never calls the vendor."""
    with env.services.context.lake() as lk:
        df = lk.sql(
            "SELECT status, started_at FROM ingest_runs ORDER BY started_at DESC LIMIT ?",
            [_VENDOR_RUNS],
        )
    since = env.now - timedelta(hours=1)
    recent = [
        str(r["status"])
        for r in df.to_dict("records")
        if (t := parse_time(r["started_at"])) is not None and t >= since
    ]
    if len(recent) >= 3 and all(s == "error" for s in recent):
        return ProbeResult("down", "Every request to the vendor in the last hour failed.")
    today = env.services.backfill.status().today
    used, limit = today.vendor_used, today.vendor_limit
    if used is not None and limit:
        if used >= limit:
            return ProbeResult(
                "degraded", "Today's data allowance is used up. It resets at midnight UTC."
            )
        if 1.0 - used / limit <= env.config.allowance_low_fraction:
            return ProbeResult("degraded", "Today's data allowance is nearly used up.")
    errors = sum(1 for s in recent if s == "error")
    if recent and errors / len(recent) > 0.2:
        return ProbeResult("degraded", "Some requests to the vendor failed in the last hour.")
    return ProbeResult("up", "The vendor answers our requests.")


@status_probe("backfill", name="Backfill", group="data", order=21)
def backfill(env: ProbeEnv) -> ProbeResult:
    """The full backfill inside the app, from its own bounded status."""
    view = env.services.backfill.status()
    stale = view.summary_age_seconds
    if view.state == "off":
        return ProbeResult("off", "The backfill does not run inside the app.")
    if view.state == "failed":
        return ProbeResult("down", "The backfill stopped with an error.")
    if view.state == "stopped":
        if view.last_stop and "budget" in view.last_stop:
            return ProbeResult(
                "degraded", "The backfill used today's allowance and waits for the reset."
            )
        return ProbeResult("degraded", "The backfill was stopped.")
    if view.state in ("paused", "pausing"):
        return ProbeResult("degraded", "The backfill is paused.")
    if view.note is not None or (
        stale is not None and stale > env.config.backfill_stale_minutes * 60
    ):
        return ProbeResult("degraded", "The backfill progress is slow to refresh.")
    if view.state == "finished":
        return ProbeResult("up", "The backfill has finished.")
    if view.state == "idle":
        return ProbeResult("up", "The backfill is ready and not running.")
    return ProbeResult("up", "The backfill is running.")


@status_probe(
    "freshness",
    name="Data freshness",
    group="data",
    order=22,
    refresh="freshness_refresh_seconds",
)
def freshness(env: ProbeEnv) -> ProbeResult:
    """The health report's daily bar freshness over the production universe."""
    report = env.services.operations.health_report()
    checks = [c for c in report.checks if c.name.startswith("freshness:")]
    if not checks:
        return ProbeResult("off", "No production universe is set, so nothing is tracked.")
    fresh = sum(1 for c in checks if c.ok)
    if fresh == len(checks):
        return ProbeResult("up", "Every tracked market has its latest daily prices.")
    if fresh == 0:
        return ProbeResult("down", "No tracked market has its latest daily prices.")
    return ProbeResult("degraded", "Some tracked markets are missing their latest daily prices.")


@status_probe("lake", name="Data lake", group="data", order=23)
def lake(env: ProbeEnv) -> ProbeResult:
    """One tiny read of the lake through the app's own read path."""
    started = time.monotonic()
    with env.services.context.lake() as lk:
        lk.sql("SELECT 1 AS ok")
    took = time.monotonic() - started
    if took > env.config.lake_slow_seconds:
        return ProbeResult("degraded", "The data lake answers slowly.")
    return ProbeResult("up", "The data lake answers.")


@status_probe("ingest", name="Daily ingest", group="data", order=24)
def ingest(env: ProbeEnv) -> ProbeResult:
    """The newest daily prices ingest that stored bars."""
    with env.services.context.lake() as lk:
        df = lk.sql(
            "SELECT status, started_at FROM ingest_runs"
            " WHERE kind = 'prices' ORDER BY started_at DESC LIMIT 20"
        )
    rows = df.to_dict("records")
    good = next((r for r in rows if r["status"] in ("ok", "partial")), None)
    if good is None:
        if rows:
            return ProbeResult("down", "No daily prices ingest has stored prices lately.")
        return ProbeResult("unknown", "No daily prices ingest has run yet.")
    ran = parse_time(good["started_at"])
    late = weekday_seconds(ran, env.now) if ran else 0.0
    cfg = env.config
    if late > cfg.ingest_down_hours * 3600:
        return ProbeResult("down", "The daily prices are more than two trading days old.")
    if str(rows[0]["status"]) == "error":
        return ProbeResult("degraded", "The last daily prices ingest failed.")
    if late > cfg.ingest_late_hours * 3600:
        return ProbeResult("degraded", "The daily prices are a day late.")
    if str(rows[0]["status"]) == "partial":
        return ProbeResult("degraded", "The last daily prices ingest finished in part.")
    return ProbeResult("up", "The daily prices are up to date.")

"""Data: the market data vendor, the backfill, data freshness, the lake and
the daily ingest. Never a ticker, a call count or a quota number."""

from __future__ import annotations

import re
import time
from datetime import timedelta

from stonks.app.status_board.probes._common import late_seconds, parse_time
from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe

#: The vendor's newest ingest runs that the vendor rule reads.
_VENDOR_RUNS = 20

#: Error types that are the vendor's own answer about one request, not the
#: vendor failing: an unknown or delisted ticker, a used-up allowance, a
#: plan without that data, a throttle.
_NOT_AN_OUTAGE = re.compile(
    r"^(\w*UnknownSymbol\w*|\w*UnknownTicker\w*|\w*QuotaExceeded\w*|\w*FreeTier\w*"
    r"|\w*Unsupported\w*|\w*RateLimited\w*|\w*FieldParse\w*|ValidationError"
    r"|JSONDecodeError)\b"
)
#: Error text of a request that never got a good answer: no connection, a
#: timeout, a TLS failure, a refused key or a server error.
_OUTAGE = re.compile(
    r"ConnectionError|ConnectTimeout|ReadTimeout|Timeout|timed out|Max retries"
    r"|SSLError|NameResolution|AllEndpointsFailed|Unauthori[sz]ed|Forbidden"
    r"|\b(?:401|403|5\d\d)\b",
    re.IGNORECASE,
)


def vendor_outage(error: str | None) -> bool:
    """True when a failed run's error says the vendor did not answer."""
    if not error:
        return False
    if _NOT_AN_OUTAGE.match(error):
        return False
    return bool(_OUTAGE.search(error))


@status_probe("vendor", name="Market data vendor", group="data", order=20, audience="everyone")
def vendor(env: ProbeEnv) -> ProbeResult:
    """Today's allowance from the vendor's own count (the backfill reads it),
    then the vendor's ingest runs of the last hour, daily and backfill
    alike. Only transport, key and server failures count: a delisted
    ticker or a budget stop is not the vendor failing. Never calls it."""
    today = env.services.backfill.status().today
    used, limit = today.vendor_used, today.vendor_limit
    if used is not None and limit and used >= limit:
        return ProbeResult(
            "degraded", "Today's data allowance is used up. It resets at midnight UTC."
        )
    with env.services.context.lake() as lk:
        df = lk.sql(
            # the raw vendor error sits in error_detail (REQ-DATA-ING-10)
            "SELECT status, started_at, COALESCE(error_detail, error) AS error"
            " FROM ingest_runs WHERE source = ?"
            " ORDER BY started_at DESC LIMIT ?",
            [env.config.vendor_source, _VENDOR_RUNS],
        )
    since = env.now - timedelta(hours=1)
    recent = [
        str(r["status"]) == "error" and vendor_outage(r.get("error"))
        for r in df.to_dict("records")
        if (t := parse_time(r["started_at"])) is not None and t >= since
    ]
    if len(recent) >= 3 and all(recent):
        return ProbeResult("down", "Every request to the vendor in the last hour failed.")
    if recent and sum(recent) / len(recent) > 0.2:
        return ProbeResult("degraded", "Some requests to the vendor failed in the last hour.")
    if used is not None and limit and 1.0 - used / limit <= env.config.allowance_low_fraction:
        return ProbeResult("up", "The vendor answers. Today's data allowance is nearly used up.")
    return ProbeResult("up", "The vendor answers our requests.")


#: How the backfill's last run ended (``StopReason``) when it waits for
#: tomorrow's allowance.
_BUDGET_STOPS = frozenset({"budget", "cap"})


@status_probe("backfill", name="Backfill", group="data", order=21)
def backfill(env: ProbeEnv) -> ProbeResult:
    """The full backfill inside the app, from its own bounded status.
    Paused, stopped or waiting for tomorrow's allowance is normal work."""
    view = env.services.backfill.status()
    stale = view.summary_age_seconds
    if view.state == "off":
        return ProbeResult("off", "The backfill does not run inside the app.")
    if view.state == "failed":
        return ProbeResult("down", "The backfill stopped with an error.")
    if view.state == "stopped":
        if view.last_stop in _BUDGET_STOPS:
            return ProbeResult("up", "The backfill used today's allowance and waits for the reset.")
        return ProbeResult("up", "The backfill was stopped.")
    if view.state in ("paused", "pausing"):
        return ProbeResult("up", "The backfill is paused.")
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
    if any(c.name == "freshness" and not c.ok for c in report.checks):
        # the health report's guard row: the check itself crashed
        return ProbeResult("unknown", "The freshness check could not run.")
    checks = [c for c in report.checks if c.name.startswith("freshness:")]
    if not checks:
        return ProbeResult("off", "No production universe is set, so nothing is tracked.")
    fresh = sum(1 for c in checks if c.ok)
    if fresh == len(checks):
        return ProbeResult("up", "Every tracked market has its latest daily prices.")
    if fresh == 0:
        return ProbeResult("down", "No tracked market has its latest daily prices.")
    return ProbeResult("degraded", "Some tracked markets are missing their latest daily prices.")


@status_probe(
    "lake", name="Data lake", group="data", order=23, on_error="down", audience="everyone"
)
def lake(env: ProbeEnv) -> ProbeResult:
    """One tiny read of the lake through the app's own read path."""
    started = time.monotonic()
    with env.services.context.lake() as lk:
        lk.sql("SELECT 1 AS ok")
    took = time.monotonic() - started
    if took > env.config.lake_slow_seconds:
        return ProbeResult("degraded", "The data lake answers slowly.")
    return ProbeResult("up", "The data lake answers.")


#: The scheduler action of the daily prices ingest.
_INGEST_ACTION = "ingest_prices"


@status_probe("ingest", name="Daily ingest", group="data", order=24)
def ingest(env: ProbeEnv) -> ProbeResult:
    """The scheduled daily prices ingest's own runs (``scheduled_runs``),
    so backfill units never hide or fake its state."""
    if not env.services.schedule.runs_here(_INGEST_ACTION):
        return ProbeResult("off", "The daily prices ingest is not scheduled here.")
    with env.services.context.state() as state:
        rows = state.sql(
            "SELECT status, started_at FROM scheduled_runs"
            " WHERE action = 'ingest_prices' ORDER BY started_at DESC LIMIT 20"
        )
    finished = [r for r in rows if str(r["status"]) in ("succeeded", "failed")]
    good = next((r for r in finished if str(r["status"]) == "succeeded"), None)
    if good is None:
        if finished:
            return ProbeResult("down", "No daily prices ingest has succeeded lately.")
        return ProbeResult("off", "No daily prices ingest has run yet.")
    ran = parse_time(good["started_at"])
    cfg = env.config
    late = (
        late_seconds(ran, env.now, cfg.calendar, over=cfg.ingest_late_hours * 3600) if ran else 0.0
    )
    if late > cfg.ingest_down_hours * 3600:
        return ProbeResult("down", "The daily prices are more than two trading days old.")
    if str(finished[0]["status"]) == "failed":
        return ProbeResult("degraded", "The last daily prices ingest failed.")
    if late > cfg.ingest_late_hours * 3600:
        return ProbeResult("degraded", "The daily prices are a day late.")
    return ProbeResult("up", "The daily prices are up to date.")

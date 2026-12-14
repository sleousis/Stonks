"""Trading: the daily tick, safety halts, the broker and reconciliation.

Never a halt reason, a portfolio, a person or an amount.
"""

from __future__ import annotations

from stonks.app.status_board.probes._common import in_session, late_seconds, parse_time
from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe
from stonks.production import broker_health
from stonks.production import halts as halt_store


@status_probe("tick", name="Daily tick", group="trading", order=40)
def tick(env: ProbeEnv) -> ProbeResult:
    """The newest production tick run."""
    with env.services.context.state() as state:
        rows = state.sql(
            "SELECT status, started_at FROM tick_runs ORDER BY started_at DESC LIMIT 1"
        )
    if not rows:
        return ProbeResult("off", "No daily tick has run yet.")
    status = str(rows[0]["status"])
    started = parse_time(rows[0]["started_at"])
    since = max(0.0, (env.now - started).total_seconds()) if started else 0.0
    if status == "running":
        if since > env.settings.production.health.stuck_tick_minutes * 60:
            return ProbeResult("down", "The daily tick looks stuck.")
        return ProbeResult("up", "The daily tick is running now.")
    cfg = env.config
    late = (
        late_seconds(started, env.now, cfg.calendar, over=cfg.tick_late_hours * 3600)
        if started
        else 0.0
    )
    if late > 2 * env.config.tick_late_hours * 3600:
        return ProbeResult("down", "No daily tick has run for two trading days.")
    if status == "error":
        return ProbeResult("degraded", "The last daily tick failed.")
    if late > env.config.tick_late_hours * 3600:
        return ProbeResult("degraded", "The daily tick is late.")
    if status == "partial":
        return ProbeResult("degraded", "The last daily tick finished in part.")
    return ProbeResult("up", "The last daily tick finished.")


@status_probe("halts", name="Trading safety halts", group="trading", order=41)
def halts(env: ProbeEnv) -> ProbeResult:
    """Halts in force today. Never down: a halt is the system working."""

    with env.services.context.state() as state:
        active = (
            halt_store.list_halts(state, on=env.now.date())
            if halt_store.halts_enabled(state)
            else []
        )
    if active:
        return ProbeResult("degraded", "Some trading is paused by a safety halt.")
    return ProbeResult("up", "No safety halt is in force.")


@status_probe(
    "broker", name="Broker connection", group="trading", order=42, audience="broker_books"
)
def broker(env: ProbeEnv) -> ProbeResult:
    """The IB Gateways the broker health job checks. Down only while the
    market is open: outside it the broker's own resets are expected."""

    with env.services.context.state() as state:
        gateways = broker_health.gateway_statuses(state)
    if not gateways:
        if env.settings.brokers.kind == "simulated":
            return ProbeResult("off", "Orders go to the simulated broker.")
        return ProbeResult("off", "No broker check has run yet.")
    limit = env.settings.brokers.ibkr.health.alert_after_failures
    broken = [
        g for g in gateways if g.fault or (not g.connected and g.consecutive_failures >= limit)
    ]
    if broken:
        if in_session(env.now, env.config.calendar):
            since = min((t for g in broken if (t := parse_time(g.down_since))), default=None)
            return ProbeResult("down", "The broker connection is down.", since)
        # the broker's nightly and weekend resets: no order is due now
        return ProbeResult("degraded", "The broker does not answer outside market hours.")
    if any(not g.connected for g in gateways):
        return ProbeResult("degraded", "The broker did not answer the last check.")
    return ProbeResult("up", "The broker answers.")


@status_probe("reconcile", name="Reconciliation", group="trading", order=43)
def reconcile(env: ProbeEnv) -> ProbeResult:
    """The newest reconcile run of each live book."""
    with env.services.context.state() as state:
        rows = state.sql(
            "SELECT portfolio_id, status, taken_at FROM reconcile_reports"
            " ORDER BY taken_at DESC LIMIT 200"
        )
    newest: dict[str, tuple[str, str]] = {}
    for r in rows:
        newest.setdefault(str(r["portfolio_id"]), (str(r["status"]), str(r["taken_at"])))
    if not newest:
        return ProbeResult("off", "No live book reconciles with a broker.")
    statuses = {s for s, _ in newest.values()}
    if "drift" in statuses:
        return ProbeResult("down", "A live book differs from the broker.")
    if "fault" in statuses:
        if in_session(env.now, env.config.calendar):
            return ProbeResult("down", "The last check with the broker failed.")
        return ProbeResult(
            "degraded", "The last check with the broker failed outside market hours."
        )
    if statuses & {"warn", "outage"}:
        return ProbeResult("degraded", "The last check found small differences or no answer.")
    oldest = min(
        (t for _, at in newest.values() if (t := parse_time(at)) is not None), default=None
    )
    cfg = env.config
    late = (
        late_seconds(oldest, env.now, cfg.calendar, over=cfg.reconcile_late_hours * 3600)
        if oldest
        else 0.0
    )
    if late > env.config.reconcile_late_hours * 3600:
        return ProbeResult("degraded", "A live book has not been checked lately.")
    return ProbeResult("up", "Live books match the broker.")

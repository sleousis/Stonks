"""Operational health checks behind ``stonks health`` (roadmap 2.5b).

Checks:

- ``freshness:<ticker>``: latest daily bar is at most ``max_bar_age_days``
  calendar days old (no bars at all is unhealthy);
- ``stuck_ticks``: no ``tick_runs`` row sits in ``running`` longer than
  ``stuck_tick_minutes`` (a crashed or hung tick);
- ``stuck_ingest_runs``: an ``ingest_runs`` row whose process still runs it
  made no progress for ``stuck_ingest_minutes`` (rows of a dead process are
  closed as interrupted instead, see :mod:`stonks.store.ingest_runs`);
- ``ingest_failures``: no ingest run with status ``error`` started within
  ``ingest_failure_lookback_hours``;
- ``price_check`` and ``price_gap``: the newest second-source price check
  (roadmap 23.6). A systematic gap fails ``price_check`` and keeps the
  operational halt open; held tickers fail ``price_gap``.

A check that itself crashes (missing table, locked file) is reported as
failed rather than raised: a health command that dies is not a healthy one.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from stonks.config import HealthConfig
from stonks.logging import get_logger
from stonks.notify import Notification, Notifier
from stonks.store.bars import prices_relation
from stonks.store.ingest_runs import owner_gone
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.health")


@dataclass(frozen=True)
class HealthCheck:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class HealthReport:
    checks: list[HealthCheck]
    checked_at: datetime

    @property
    def healthy(self) -> bool:
        return all(c.ok for c in self.checks)

    @property
    def failures(self) -> list[HealthCheck]:
        return [c for c in self.checks if not c.ok]


def check_health(
    state: SqliteState,
    lake: DuckDBLake,
    universe: Sequence[str],
    config: HealthConfig,
    now: datetime | None = None,
    *,
    settings: Any | None = None,
) -> HealthReport:
    """Every check. With ``settings`` it also checks the off-machine backup
    when ``[backup.offsite]`` is on."""
    now = now or datetime.now(UTC)
    checks: list[HealthCheck] = []
    checks.extend(_guard("freshness", lambda: _freshness(lake, universe, config, now)))
    checks.extend(_guard("stuck_ticks", lambda: [_stuck_ticks(state, config, now)]))
    checks.extend(_guard("stuck_ingest_runs", lambda: [_stuck_ingest(lake, config, now)]))
    checks.extend(_guard("ingest_failures", lambda: [_ingest_failures(lake, config, now)]))
    checks.extend(_guard("var_violations", lambda: [_var_violations(state, now)]))
    checks.extend(_guard("lab_queue", lambda: [_lab_queue(state, config, now)]))
    checks.extend(_guard("broker", lambda: _broker_gateways(state)))
    checks.extend(_guard("price_check", lambda: _price_check(state)))
    if settings is not None and settings.backup.offsite.enabled:
        checks.extend(_guard("offsite_backup", lambda: [offsite_backup_check(settings, now)]))
    report = HealthReport(checks=checks, checked_at=now)
    _log.info(
        "health.checked",
        healthy=report.healthy,
        failed=[c.name for c in report.failures],
    )
    return report


def notify_unhealthy(report: HealthReport, notifier: Notifier) -> None:
    if report.healthy:
        return
    failed = [c.name for c in report.failures]
    notifier.notify(
        Notification(
            level="error",
            title="stonks health check failed",
            message="; ".join(f"{c.name}: {c.detail}" for c in report.failures),
            fields={"failed_checks": failed, "checked_at": report.checked_at.isoformat()},
        )
    )


# ---- individual checks -----------------------------------------------------


def _broker_gateways(state: SqliteState) -> list[HealthCheck]:
    """``broker:<gateway>`` per IB Gateway the ``broker_health`` job has
    seen (roadmap 19.4). Never opens the operational halt: an outage only
    skips or pauses the gateway's own portfolios."""
    from stonks.production.broker_health import gateway_health_checks

    return gateway_health_checks(state)


def _price_check(state: SqliteState) -> list[HealthCheck]:
    """``price_check`` and ``price_gap`` from the newest second-source price
    check (roadmap 23.6). A systematic gap keeps the operational halt open."""
    from stonks.production.price_check import price_check_health

    return price_check_health(state)


def offsite_backup_check(settings: Any, now: datetime) -> HealthCheck:
    """``offsite_backup``: the age of the newest copy in the bucket."""
    from stonks.ops.offsite.service import offsite_health

    result = offsite_health(settings, now=now)
    return HealthCheck(name="offsite_backup", ok=result.ok, detail=result.detail)


def _guard(name: str, fn: Callable[[], list[HealthCheck]]) -> list[HealthCheck]:
    try:
        return fn()
    except Exception as exc:
        _log.error("health.check_crashed", check=name, error=str(exc))
        return [HealthCheck(name=name, ok=False, detail=f"check error: {exc}")]


def _freshness(
    lake: DuckDBLake, universe: Sequence[str], config: HealthConfig, now: datetime
) -> list[HealthCheck]:
    if not universe:
        return []
    df = lake.sql(
        f"SELECT ticker, MAX(date) AS latest FROM {prices_relation(lake, universe)}"
        " WHERE ticker = ANY(?) GROUP BY ticker",
        [list(universe)],
    )
    latest: dict[str, date] = {
        ticker: _as_date(day) for ticker, day in zip(df["ticker"], df["latest"], strict=True)
    }
    today = now.astimezone(UTC).date()
    checks = []
    for ticker in universe:
        name = f"freshness:{ticker}"
        last = latest.get(ticker)
        if last is None:
            checks.append(HealthCheck(name=name, ok=False, detail="no daily bars"))
            continue
        age = (today - last).days
        ok = age <= config.max_bar_age_days
        checks.append(
            HealthCheck(
                name=name,
                ok=ok,
                detail=f"latest bar {last.isoformat()} ({age}d old, max {config.max_bar_age_days}d)",
            )
        )
    return checks


def _stuck_ticks(state: SqliteState, config: HealthConfig, now: datetime) -> HealthCheck:
    cutoff = now - timedelta(minutes=config.stuck_tick_minutes)
    rows = state.sql("SELECT id, started_at FROM tick_runs WHERE status = 'running'")
    stuck = [r["id"] for r in rows if _parse_iso(r["started_at"]) < cutoff]
    if stuck:
        return HealthCheck(
            name="stuck_ticks",
            ok=False,
            detail=f"running > {config.stuck_tick_minutes}m: {', '.join(stuck)}",
        )
    return HealthCheck(name="stuck_ticks", ok=True, detail="none")


# ``ingest_runs`` timestamps are naive TIMESTAMPs that DuckDB wrote in the
# session time zone, so ages are computed in SQL via TIMESTAMPTZ casts
# against a tz-aware ``now`` rather than compared as naive datetimes.
_AGE_MINUTES = "(epoch(CAST(? AS TIMESTAMPTZ)) - epoch(CAST(started_at AS TIMESTAMPTZ))) / 60.0"


_HEARTBEAT_AGE_MINUTES = (
    "(epoch(CAST(? AS TIMESTAMPTZ))"
    " - epoch(CAST(COALESCE(heartbeat_at, started_at) AS TIMESTAMPTZ))) / 60.0"
)


def _stuck_ingest(lake: DuckDBLake, config: HealthConfig, now: datetime) -> HealthCheck:
    """A data update whose process still runs it but that made no progress
    for ``stuck_ingest_minutes`` (a hang). A long update that keeps
    finishing units is not stuck, and a row whose process is gone was
    interrupted, not stuck: recovery closes it
    (:mod:`stonks.store.ingest_runs`)."""
    rows = lake.con.execute(
        "SELECT id, kind, owner, started_at FROM ingest_runs"
        f" WHERE status = 'running' AND {_HEARTBEAT_AGE_MINUTES} > ? ORDER BY id",
        [now.isoformat(), config.stuck_ingest_minutes],
    ).fetchall()
    stuck = [
        (run_id, kind)
        for run_id, kind, owner, started_at in rows
        if not owner_gone(lake.path, run_id, owner, started_at, now)
    ]
    if stuck:
        runs = ", ".join(f"#{i} ({k})" for i, k in stuck)
        return HealthCheck(
            name="stuck_ingest_runs",
            ok=False,
            detail=f"no progress for > {config.stuck_ingest_minutes}m: {runs}",
        )
    return HealthCheck(name="stuck_ingest_runs", ok=True, detail="none")


def _ingest_failures(lake: DuckDBLake, config: HealthConfig, now: datetime) -> HealthCheck:
    df = lake.sql(
        f"SELECT id, kind, error FROM ingest_runs WHERE status = 'error' AND {_AGE_MINUTES} <= ? "
        "ORDER BY id",
        [now.isoformat(), config.ingest_failure_lookback_hours * 60],
    )
    if len(df):
        runs = ", ".join(f"#{i} ({k})" for i, k in zip(df["id"], df["kind"], strict=True))
        return HealthCheck(
            name="ingest_failures",
            ok=False,
            detail=f"failed in last {config.ingest_failure_lookback_hours}h: {runs}",
        )
    return HealthCheck(name="ingest_failures", ok=True, detail="none")


def _var_violations(state: SqliteState, now: datetime) -> HealthCheck:
    """BL-47: warns when a portfolio's rolling 95% VaR violation ratio is
    outside the band (the risk model is off), once enough days are scored."""
    from stonks.production.risk_metrics import (
        RiskMonitorSettings,
        latest_portfolio_rows,
        risk_snapshots_enabled,
    )

    if not risk_snapshots_enabled(state):
        return HealthCheck(name="var_violations", ok=True, detail="no risk_snapshots table")
    settings = RiskMonitorSettings()
    rows = latest_portfolio_rows(state, now.astimezone(UTC).date())
    off = [
        f"{r.portfolio_id} ratio {r.violation_ratio_95:.2f} over {r.window_days}d"
        for r in rows
        if r.ratio_out_of_band(settings)
    ]
    if off:
        band = f"{settings.ratio_low:g}-{settings.ratio_high:g}"
        return HealthCheck(
            name="var_violations", ok=False, detail=f"outside {band}: {', '.join(off)}"
        )
    judged = any(
        r.window_days >= settings.min_window and r.violation_ratio_95 is not None for r in rows
    )
    # The console reads "not enough days yet" as its own state, not a pass.
    detail = "within band" if judged else "not enough days yet"
    return HealthCheck(name="var_violations", ok=True, detail=detail)


def _lab_queue(state: SqliteState, config: HealthConfig, now: datetime) -> HealthCheck:
    """Roadmap 14.9: lab worker jobs wait with no live worker, or lost one."""
    from stonks.lab.offload.health import queue_health

    if "lab_workers" not in state.tables():
        return HealthCheck(name="lab_queue", ok=True, detail="no lab queue table")
    ok, detail = queue_health(state, stuck_minutes=config.stuck_lab_queue_minutes, now=now)
    return HealthCheck(name="lab_queue", ok=ok, detail=detail)


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    # pandas Timestamp
    return value.date()  # type: ignore[attr-defined]

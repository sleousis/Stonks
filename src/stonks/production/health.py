"""Operational health checks behind ``stonks health`` (roadmap 2.5b).

Checks:

- ``freshness:<ticker>``: at most ``max_missed_sessions`` sessions of the
  ticker's own exchange are missing (:mod:`stonks.scheduling.freshness`), or
  the latest daily bar is at most ``max_bar_age_days`` calendar days old
  when no calendar knows the exchange (no bars at all is unhealthy). It
  opens the global operational halt once the bar is older than that limit
  too: a short outage is seen at once and paper goes on (REQ-DATA-LOSS-2).
  A ticker with a damaged bar file fails like one with no bars;
- ``coin_freshness:<ticker>`` (with settings): each coin a real-money
  portfolio holds has a daily bar at most ``max_coin_bar_age_days`` old,
  weekends included (REQ-LEAD-COIN-4). It never opens the operational halt;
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
- ``local_backup`` (with settings): the newest verified local backup is at
  most ``[status_board] backup_late_hours`` old and the last attempt did
  not fail (REQ-OPS-BAK-23). No backup yet is a warning. ``offsite_backup`` does the same for the copy
  off the machine while ``[backup.offsite]`` is on.
- ``vendor_prices`` and ``price_fallback`` (with settings): the real-money
  price source gave the last full session, and no production ticker runs on
  a fallback source's bars (:mod:`stonks.production.price_loss`). Neither
  opens the global operational halt.
- ``disk_space``: the disk holding the lake has at least
  ``min_free_disk_pct`` percent and ``min_free_disk_gb`` GB free
  (REQ-OPS-HLT-9). It never opens the operational halt.
- ``scheduler_heartbeat``, ``missed_fires``, ``access_rates`` and (with
  settings) ``vendor_budget``: how the install runs, see
  :mod:`stonks.production.ops_checks`. None opens the operational halt.
- ``deputy`` (with settings): while a portfolio trades real money, a deputy
  who can stop it is named and has signed in lately (REQ-OPS-ABS-1). A
  warning, see :mod:`stonks.production.deputy_check`.
- ``deputy_practice`` (with settings): the deputy practised stopping a paper
  portfolio within ``deputy_practice_days`` (REQ-OPS-ABS-6). Always a
  warning, see :mod:`stonks.production.deputy_practice`.
- ``notification_backlog``, ``notification_worker`` and
  ``notification_dead`` (REQ-NOTIF-OPS-2): deliveries waiting longer than
  ``delivery_waiting_minutes``, whether a worker delivers, and what was
  given up in the last 24 hours per channel. ``notification_stalled``
  (REQ-NOTIF-OPS-3): no delivery went out for ``delivery_stalled_minutes``
  while one was due as long, which alerts every admin. None opens the
  operational halt.
- ``lake_open``: DuckDB opens the lake file (REQ-DATA-STORE-14). While it
  does not, every check that reads the lake is left out.
- ``backfill_stalled`` and ``data_job:<job>`` (with settings): a running
  backfill moves, and how old each scheduled data job's last success is
  (:mod:`stonks.production.data_checks`). Neither opens the halt.
- ``fx_rates``: one warning when a holding's currency has no fresh exchange
  rate into its portfolio's base currency (REQ-BOOKS-FX-6).

- ``clock`` (with settings and ``clock_server``): the server clock is at
  most ``max_clock_skew_seconds`` off a time server (REQ-OPS-DEP-22). A
  server that does not answer is a warning. Never opens the halt.

- ``key_locations`` (with settings): the owner recorded where the keys are
  kept and confirmed it within ``key_location_confirm_days``
  (REQ-OPS-ABS-4, :mod:`stonks.production.key_locations`). Always a warning.

A check that itself crashes (missing table, locked file) is reported as
failed rather than raised: a health command that dies is not a healthy one.

A check marked ``warning`` is worth fixing but never makes the report
unhealthy, never fails the health job and never sends an alert.

:func:`notify_health_change` sends the health alert only when the set of
failing checks changes, reminds at most once a day while it stays the same,
and sends one "recovered" message when it clears (REQ-OPS-HLT-16, 21). Its
memory is the one-row ``health_alert_state`` table in the state DB.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.config import HealthConfig
from stonks.core.progress import counted
from stonks.ingest.redact import format_exception
from stonks.logging import get_logger
from stonks.notify import Notification, Notifier
from stonks.notify.events import MAX_NAMED, name_some
from stonks.notify.ops_limit import forget_problem
from stonks.ops.clock_check import TimeSource
from stonks.scheduling.freshness import SessionFreshness
from stonks.store.bars import prices_relation, read_without_damaged
from stonks.store.ingest_runs import owner_gone
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.health")


#: What everyone reads for a check that crashed. The console looks for the
#: ``check error`` prefix (``web/src/app/pages/health/health-state.ts``).
CHECK_CRASHED = "check error: an admin can see the details"


#: ``freshness`` of a ticker with a damaged bar file.
DAMAGED_BARS = "a stored price file is damaged, the next price update fetches it again"


@dataclass(frozen=True)
class HealthCheck:
    name: str
    ok: bool
    detail: str
    #: Worth fixing, but never unhealthy: no failed job, no alert, no halt.
    warning: bool = False
    #: What the alert compares instead of ``detail``, for a check whose
    #: detail moves on every run (an age): the same problem alerts once.
    alert_key: str | None = None
    #: The raw error of a check that crashed. Shown to admins only
    #: (REQ-DATA-SURF-14): it can name files and tables.
    error_detail: str | None = None
    #: ``False``: this failure of an operational check stops nobody yet.
    opens_halt: bool = True


@dataclass(frozen=True)
class HealthReport:
    checks: list[HealthCheck]
    checked_at: datetime

    @property
    def healthy(self) -> bool:
        return not self.failures

    @property
    def failures(self) -> list[HealthCheck]:
        """Failing checks, warnings left out."""
        return [c for c in self.checks if not c.ok and not c.warning]


def check_health(
    state: SqliteState,
    lake: DuckDBLake | None,
    universe: Sequence[str],
    config: HealthConfig,
    now: datetime | None = None,
    *,
    settings: Any | None = None,
    lake_problem: str | None = None,
    time_source: TimeSource | None = None,
) -> HealthReport:
    """Every check. With ``settings`` it also checks the local backup, the
    off-machine backup when ``[backup.offsite]`` is on, and the server
    clock against ``time_source`` (default: ``clock_server``). ``lake`` is
    ``None`` when it cannot be opened, and ``lake_problem`` says why."""
    from stonks.production import data_checks

    now = now or datetime.now(UTC)
    if lake is None:
        lake_problem = lake_problem or "the lake could not be opened"
    checks: list[HealthCheck] = [data_checks.lake_open_check(lake_problem)]
    if lake is not None:
        checks.extend(
            _guard("freshness", lambda: _freshness(lake, universe, config, now, state=state))
        )
    if lake is not None and settings is not None:
        checks.extend(
            _guard(
                "coin_freshness", lambda: _live_coin_freshness(state, lake, settings, config, now)
            )
        )
    checks.extend(_guard("stuck_ticks", lambda: [_stuck_ticks(state, config, now)]))
    if lake is not None:
        checks.extend(_guard("stuck_ingest_runs", lambda: [_stuck_ingest(lake, config, now)]))
        checks.extend(_guard("ingest_failures", lambda: [_ingest_failures(lake, config, now)]))
        checks.extend(_guard("fx_rates", lambda: [data_checks.fx_rates_check(state, lake, now)]))
    checks.extend(_guard("var_violations", lambda: [_var_violations(state, now)]))
    checks.extend(_guard("lab_queue", lambda: [_lab_queue(state, config, now)]))
    checks.extend(_guard("broker", lambda: _broker_gateways(state)))
    checks.extend(_guard("price_check", lambda: _price_check(state)))
    lake_path: Path | None = None
    if lake is not None:
        lake_path = lake.path
    elif settings is not None:
        lake_path = Path(settings.lake.path)
    checks.extend(_guard("disk_space", lambda: _disk_space(lake_path, config)))
    if settings is not None and lake is not None:
        checks.extend(
            _guard("vendor_prices", lambda: _vendor(state, lake, settings, universe, now))
        )
    if settings is not None:
        checks.extend(
            _guard(
                "backfill_stalled",
                lambda: [data_checks.backfill_stalled_check(settings, config, now)],
            )
        )
        checks.extend(
            _guard("data_job", lambda: data_checks.data_job_checks(state, settings, config, now))
        )
    checks.extend(_ops_checks(state, config, now, settings))
    checks.extend(_guard("notification_delivery", lambda: _deliveries(state, config, now)))
    checks.extend(_guard("notification_channels", lambda: _notify_channels(state, settings)))
    if settings is not None:
        checks.extend(_guard("local_backup", lambda: [local_backup_check(settings, now, state)]))
    if settings is not None and settings.backup.offsite.enabled:
        checks.extend(_guard("offsite_backup", lambda: [offsite_backup_check(settings, now)]))
        checks.extend(_guard("offsite_immutable", lambda: [offsite_immutable_check(settings)]))
    if settings is not None:
        checks.extend(_guard("key_locations", lambda: [_key_locations(state, config, now)]))
    if settings is not None and config.clock_server:
        checks.extend(_guard("clock", lambda: [clock_health(config, time_source)]))
    report = HealthReport(checks=checks, checked_at=now)
    _log.info(
        "health.checked",
        healthy=report.healthy,
        failed=[c.name for c in report.failures],
    )
    return report


def _ops_checks(
    state: SqliteState, config: HealthConfig, now: datetime, settings: Any | None
) -> list[HealthCheck]:
    """The scheduler heartbeat, the outside check, late fires, sign-in rates and the vendor
    budget (:mod:`stonks.production.ops_checks`)."""
    from stonks.production import ops_checks as ops
    from stonks.production.deputy_check import deputy_check
    from stonks.production.deputy_practice import practice_check

    checks: list[HealthCheck] = []
    scheduler = getattr(settings, "scheduler", None)
    if scheduler is None or scheduler.enabled:
        checks.extend(
            _guard(
                "scheduler_heartbeat", lambda: [ops.scheduler_heartbeat_check(state, config, now)]
            )
        )
    if scheduler is not None and scheduler.enabled:
        checks.extend(_guard("outside_watch", lambda: [ops.outside_watch_check(state, scheduler)]))
    checks.extend(_guard("missed_fires", lambda: [ops.missed_fires_check(state, config, now)]))
    checks.extend(_guard("power", lambda: [c for c in [ops.power_check(config)] if c]))
    checks.extend(_guard("access_rates", lambda: [ops.access_rates_check(state, config, now)]))
    if settings is not None:
        checks.extend(
            _guard("vendor_budget", lambda: [ops.vendor_budget_check(state, settings, now)])
        )
        checks.extend(_guard("deputy", lambda: [deputy_check(state, settings, config, now)]))
        checks.extend(
            _guard("deputy_practice", lambda: [practice_check(state, settings, config, now)])
        )
    return checks


#: The runbook for each check, by the part of its name before ``:``
#: (REQ-OPS-HLT-12). A check not listed gets :data:`GENERAL_RUNBOOK`.
RUNBOOKS: dict[str, str] = {
    "freshness": "docs/runbooks/data-stale.md",
    "ingest_failures": "docs/runbooks/data-stale.md",
    "stuck_ingest_runs": "docs/runbooks/data-stale.md",
    "data_job": "docs/runbooks/data-stale.md",
    "backfill_stalled": "docs/runbooks/data-stale.md",
    "price_check": "docs/runbooks/data-stale.md",
    "price_gap": "docs/runbooks/data-stale.md",
    "vendor_budget": "docs/runbooks/data-stale.md",
    "stuck_ticks": "docs/runbooks/tick-failed.md",
    "disk_space": "docs/runbooks/disk-full.md",
    "broker": "docs/runbooks/broker-outage.md",
    "local_backup": "docs/runbooks/restore.md",
    "offsite_backup": "docs/runbooks/restore.md",
    "risk_halts": "docs/runbooks/kill-switch-drill.md",
    "deploys": "docs/runbooks/deploy-failed.md",
}
#: Every other check: the scheduler, the clock, notifications, the lake.
GENERAL_RUNBOOK = "docs/runbooks/health-check-failed.md"


def runbook_for(check: str) -> str:
    """The runbook an alert links for ``check`` (REQ-OPS-HLT-12)."""
    return RUNBOOKS.get(check.split(":", 1)[0], GENERAL_RUNBOOK)


def _failures_text(failures: Sequence[HealthCheck]) -> str:
    """The first failing checks with their detail, and a count of the rest."""
    text = "; ".join(f"{c.name}: {c.detail}" for c in failures[:MAX_NAMED])
    more = len(failures) - MAX_NAMED
    return f"{text}; and {more} more" if more > 0 else text


def _stops_trading(failures: Sequence[HealthCheck]) -> bool:
    """Whether these failures open the global operational halt."""
    from stonks.production.halts import halting_checks

    return bool(halting_checks(failures))


HEALTH_FAILED_TITLE = "stonks health check failed"
HEALTH_RECOVERED_TITLE = "stonks health check recovered"


def notify_unhealthy(report: HealthReport, notifier: Notifier, *, reminder: bool = False) -> None:
    """What broke, what the system already did and the runbook for each
    failing check (REQ-OPS-HLT-12)."""
    if report.healthy:
        return
    failed = [c.name for c in report.failures]
    stopped = _stops_trading(report.failures)
    runbooks = list(dict.fromkeys(runbook_for(name) for name in failed))
    done = (
        "Trading is stopped for everyone until the checks pass (operational halt)."
        if stopped
        else "Trading goes on: nothing was stopped."
    )
    message = f"{_failures_text(report.failures)}. {done} Runbook: {', '.join(runbooks)}"
    fields: dict[str, Any] = {
        "failed_checks": failed,
        "checked_at": report.checked_at.isoformat(),
        "trading_stopped": stopped,
        "runbooks": runbooks,
    }
    if reminder:
        fields["reminder"] = True
    notifier.notify(
        Notification(
            level="error",
            title=HEALTH_FAILED_TITLE,
            message=message,
            fields=fields,
        )
    )


#: While the same checks keep failing, the alert repeats this often at most.
HEALTH_ALERT_REMINDER = timedelta(hours=24)


def notify_health_change(
    report: HealthReport, notifier: Notifier, state: SqliteState | None
) -> bool:
    """Send the health alert only when it says something new. True when a
    message went out.

    - A new or changed set of failures (name and detail, or the check's
      ``alert_key``) alerts at once.
    - The same set reminds once per :data:`HEALTH_ALERT_REMINDER`.
    - A clear after an alert sends one "recovered" info message.

    Without a state DB, or when it can't be read, every failure alerts as
    before: a lost alert is worse than a repeated one."""
    now = report.checked_at
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    failing = sorted([c.name, c.alert_key or c.detail] for c in report.failures)
    try:
        last = _last_health_alert(state) if state is not None else None
        remembered = state is not None
    except Exception as exc:
        _log.warning("health.alert_state_unreadable", error=str(exc))
        last, remembered = None, False
    if not failing:
        if last is None:
            return False
        notifier.notify(
            Notification(
                level="info",
                title=HEALTH_RECOVERED_TITLE,
                message="every health check passes again (was: "
                + name_some(name for name, _ in last[0])
                + ")",
                fields={"checked_at": now.isoformat()},
            )
        )
        _save_health_alert(state, None, now)
        if state is not None:
            # The all-clear ends the problem. The same failure soon after
            # stops trading again, so it must not be held as a repeat.
            for title in (HEALTH_FAILED_TITLE, HEALTH_RECOVERED_TITLE):
                forget_problem(state, title)
        return True
    reminder = False
    if last is not None and last[0] == failing:
        if now - last[1] < HEALTH_ALERT_REMINDER:
            return False
        reminder = True
    notify_unhealthy(report, notifier, reminder=reminder)
    if remembered:
        _save_health_alert(state, failing, now)
    return True


def _last_health_alert(state: SqliteState) -> tuple[list[list[str]], datetime] | None:
    rows = state.sql("SELECT failures, alerted_at FROM health_alert_state WHERE id = 1")
    if not rows:
        return None
    return json.loads(rows[0]["failures"]), _parse_iso(rows[0]["alerted_at"])


def _save_health_alert(
    state: SqliteState | None, failing: list[list[str]] | None, now: datetime
) -> None:
    if state is None:
        return
    try:
        if failing is None:
            state.execute("DELETE FROM health_alert_state WHERE id = 1")
        else:
            state.execute(
                "INSERT INTO health_alert_state (id, failures, alerted_at) VALUES (1, ?, ?)"
                " ON CONFLICT (id) DO UPDATE SET failures = excluded.failures,"
                " alerted_at = excluded.alerted_at",
                [json.dumps(failing), now.isoformat()],
            )
    except Exception as exc:  # the alert already went out
        _log.warning("health.alert_state_unwritable", error=str(exc))


# ---- individual checks -----------------------------------------------------


def _broker_gateways(state: SqliteState) -> list[HealthCheck]:
    """``broker:<gateway>`` per IB Gateway the ``broker_health`` job has
    seen (roadmap 19.4). Never opens the operational halt: an outage only
    skips or pauses the gateway's own portfolios."""
    from stonks.production.broker_health import gateway_health_checks

    return gateway_health_checks(state)


def _vendor(
    state: SqliteState,
    lake: DuckDBLake,
    settings: Any,
    universe: Sequence[str],
    now: datetime,
) -> list[HealthCheck]:
    """``vendor_prices`` and ``price_fallback`` (REQ-DATA-LOSS-2)."""
    from stonks.production.price_loss import vendor_checks

    return vendor_checks(state, lake, settings, universe, now)


def _price_check(state: SqliteState) -> list[HealthCheck]:
    """``price_check`` and ``price_gap`` from the newest second-source price
    check (roadmap 23.6). A systematic gap keeps the operational halt open."""
    from stonks.production.price_check import price_check_health

    return price_check_health(state)


def local_backup_check(
    settings: Any, now: datetime, state: SqliteState | None = None
) -> HealthCheck:
    """``local_backup``: the age of the newest verified local backup, and
    whether the last attempt failed (REQ-OPS-BAK-23)."""
    from stonks.ops.backup_health import local_backup_health

    result = local_backup_health(settings, now=now, state=state)
    return HealthCheck(
        name="local_backup",
        ok=result.ok,
        detail=result.detail,
        warning=result.warning,
        alert_key=result.alert_key,
    )


def offsite_backup_check(settings: Any, now: datetime) -> HealthCheck:
    """``offsite_backup``: the age of the newest copy in the bucket."""
    from stonks.ops.offsite.service import offsite_health

    result = offsite_health(settings, now=now)
    status = "ok" if result.ok else "late"
    return HealthCheck(
        name="offsite_backup",
        ok=result.ok,
        detail=result.detail,
        alert_key=f"{status}: {result.newest_id or 'none'}",
    )


def clock_health(config: HealthConfig, source: TimeSource | None = None) -> HealthCheck:
    """``clock``: how far the server clock is off a trusted time server
    (REQ-OPS-DEP-22). Past ``max_clock_skew_seconds`` it fails, and a time
    server that does not answer is a warning. Never opens the halt."""
    from stonks.ops.clock_check import read_clock

    reading = read_clock(config.clock_server, source=source)
    limit = config.max_clock_skew_seconds
    if reading.offset is None:
        return HealthCheck(
            name="clock",
            ok=False,
            warning=True,
            detail=f"not checked: {reading.problem}",
            alert_key="unknown",
        )
    off = abs(reading.offset)
    side = "ahead of" if reading.offset > 0 else "behind"
    detail = f"{off:.1f} s {side} the time server (limit {limit:g} s)"
    if off <= limit:
        return HealthCheck(name="clock", ok=True, detail=detail)
    return HealthCheck(name="clock", ok=False, detail=detail, alert_key="skewed")


def offsite_immutable_check(settings: Any) -> HealthCheck:
    """``offsite_immutable`` (REQ-OPS-BAK-15): a warning while the copies in
    the bucket carry no Object Lock, so a stolen app or bucket key could
    delete them. Never a failure: the copy itself is still there."""
    cfg = settings.backup.offsite
    if cfg.lock_days:
        return HealthCheck(
            name="offsite_immutable",
            ok=True,
            detail=f"each copy is locked for {cfg.lock_days} days ({cfg.lock_mode} mode)",
        )
    return HealthCheck(
        name="offsite_immutable",
        ok=False,
        warning=True,
        detail=(
            "the copies in the bucket can be deleted with the app's key: create a bucket with"
            " Object Lock on and set [backup.offsite] lock_days (docs/operations.md)"
        ),
    )


def _key_locations(state: SqliteState, config: HealthConfig, now: datetime) -> HealthCheck:
    from stonks.production.key_locations import key_locations_check

    return key_locations_check(state, config, now)


def _disk_space(lake_path: Path | None, config: HealthConfig) -> list[HealthCheck]:
    """``disk_space``: free space on the disk holding the lake, against both
    limits. The detail names sizes only, never the path. The backfill
    pauses itself on the same answer (``ops.disk.check_floor``)."""
    from stonks.ops.disk import check_floor

    if lake_path is None or str(lake_path) == ":memory:":
        return []
    found = check_floor(
        lake_path.parent, min_pct=config.min_free_disk_pct, min_gb=config.min_free_disk_gb
    )
    if found.problem is None:
        return [HealthCheck(name="disk_space", ok=True, detail=found.detail)]
    detail = f"{found.problem}. See docs/runbooks/disk-full.md"
    return [HealthCheck(name="disk_space", ok=False, detail=detail)]


def _deliveries(state: SqliteState, config: HealthConfig, now: datetime) -> list[HealthCheck]:
    """The notification outbox (REQ-NOTIF-OPS-2). Details name counts and
    channels only, never a person or a message."""
    from stonks.notify.heartbeat import read_delivery_status

    limit = config.delivery_waiting_minutes
    stall = config.delivery_stalled_minutes
    found = read_delivery_status(state, now=now, waiting_minutes=limit, stalled_minutes=stall)
    beat = found.last_pass_at
    if beat is None:
        ran = "no delivery worker has run here yet"
    else:
        ran = f"a delivery worker last ran at {beat:%Y-%m-%d %H:%M} UTC"
    delivering = beat is not None and now - beat <= timedelta(minutes=limit)
    if delivering:
        ran = "a delivery worker is sending"
    dead = ", ".join(f"{channel} {n}" for channel, n in found.dead.items())
    return [
        HealthCheck(
            name="notification_backlog",
            ok=not found.waiting,
            detail=f"{counted(found.waiting, 'notification')} waiting over {limit} min",
            alert_key="waiting",
        ),
        # With nothing to send, a machine that runs no worker (a development
        # copy, the shell) is only a warning.
        HealthCheck(
            name="notification_worker",
            ok=delivering or (beat is None and not found.waiting),
            detail=ran,
            warning=not found.waiting,
            alert_key="stopped",
        ),
        # REQ-NOTIF-OPS-3: a failing check alerts every admin (a system
        # event through the outbox), and their feed shows it even then.
        HealthCheck(
            name="notification_stalled",
            ok=not found.stalled,
            detail=(
                f"nothing delivered for {stall} min while"
                f" {counted(found.stalled, 'notification')} waited"
                if found.stalled
                else "deliveries go out"
            ),
            alert_key="stalled",
        ),
        HealthCheck(
            name="notification_dead",
            ok=not found.dead,
            detail=f"given up in the last 24 h: {dead or 'none'}",
            warning=True,
        ),
    ]


def _notify_channels(state: SqliteState, settings: Any | None) -> list[HealthCheck]:
    """Which outside channels can send (REQ-NOTIF-OPS-6): ``settings.notify``
    when it is set, else the environment, as the delivery worker reads it."""
    from stonks.notify.settings import NotifySettings
    from stonks.production.channel_checks import notify_channel_checks

    notify = getattr(settings, "notify", None)
    if not isinstance(notify, NotifySettings):
        notify = NotifySettings.from_env()
    return notify_channel_checks(state, notify)


def _guard(name: str, fn: Callable[[], list[HealthCheck]]) -> list[HealthCheck]:
    try:
        return fn()
    except Exception as exc:
        _log.error("health.check_crashed", check=name, error=str(exc))
        return [
            HealthCheck(
                name=name, ok=False, detail=CHECK_CRASHED, error_detail=format_exception(exc)
            )
        ]


#: A ticker's freshness on a fresh install: what to do first (REQ-OPS-HLT-17).
NO_DATA_YET = (
    "no data yet: run the first data update (Data > Updates in the console,"
    " or stonks ingest prices)"
)


def _fresh_install(lake: DuckDBLake, state: SqliteState | None) -> bool:
    """No trading run ever happened here, no data update ever stored a
    price, and the lake holds no bar at all. Asked only when none of the
    checked tickers has a bar."""
    if state is None or state.sql("SELECT 1 AS x FROM tick_runs LIMIT 1"):
        return False
    loaded = lake.sql("SELECT 1 AS x FROM ingest_runs WHERE tickers_ok > 0 LIMIT 1")
    if len(loaded):
        return False
    try:
        return len(lake.sql("SELECT 1 AS x FROM bars LIMIT 1")) == 0
    except Exception:  # a Parquet lake with no file yet has no bars view
        return True


def _freshness(
    lake: DuckDBLake,
    universe: Sequence[str],
    config: HealthConfig,
    now: datetime,
    *,
    state: SqliteState | None = None,
) -> list[HealthCheck]:
    """One check per ticker. On a fresh install (the lake has no bar and no
    trading run ever happened) each is a warning that names the first step,
    so the page is not a wall of red and no halt opens (REQ-OPS-HLT-17)."""
    if not universe:
        return []
    df, damaged = read_without_damaged(
        lake,
        universe,
        "1d",
        lambda names: lake.sql(
            f"SELECT ticker, MAX(date) AS latest FROM {prices_relation(lake, names)}"
            " WHERE ticker = ANY(?) GROUP BY ticker",
            [names],
        ),
    )
    latest: dict[str, date] = {
        ticker: _as_date(day) for ticker, day in zip(df["ticker"], df["latest"], strict=True)
    }
    today = now.astimezone(UTC).date()
    if not latest and not damaged and _fresh_install(lake, state):
        return [
            HealthCheck(name=f"freshness:{t}", ok=False, warning=True, detail=NO_DATA_YET)
            for t in universe
        ]
    rule = SessionFreshness(now)
    checks = []
    for ticker in universe:
        name = f"freshness:{ticker}"
        last = latest.get(ticker)
        if ticker in damaged:
            checks.append(HealthCheck(name=name, ok=False, detail=DAMAGED_BARS))
            continue
        if last is None:
            checks.append(HealthCheck(name=name, ok=False, detail="no daily bars"))
            continue
        missed = rule.missed(ticker, last)
        age = (today - last).days
        too_old = age > config.max_bar_age_days
        if missed is None:
            ok = not too_old
            why = f"{age}d old, max {config.max_bar_age_days}d"
        else:
            ok = missed <= config.max_missed_sessions
            why = f"{counted(missed, 'session')} missed, max {config.max_missed_sessions}"
        detail = f"latest bar {last.isoformat()} ({why})"
        checks.append(HealthCheck(name=name, ok=ok, detail=detail, opens_halt=too_old))
    return checks


def _live_coin_freshness(
    state: SqliteState, lake: DuckDBLake, settings: Any, config: HealthConfig, now: datetime
) -> list[HealthCheck]:
    """``coin_freshness:<ticker>`` for each coin a real-money portfolio
    holds (REQ-LEAD-COIN-4). None held: no check."""
    from stonks.production.live.coins import live_coin_holdings, live_coin_tickers

    coins = live_coin_tickers(live_coin_holdings(state, settings, now=now))
    if not coins:
        return []
    df = lake.sql(
        f"SELECT ticker, MAX(date) AS latest FROM {prices_relation(lake, coins)}"
        " WHERE ticker = ANY(?) GROUP BY ticker",
        [coins],
    )
    latest = {t: _as_date(d) for t, d in zip(df["ticker"], df["latest"], strict=True)}
    return coin_freshness(latest, coins, config, now)


def coin_freshness(
    latest: Mapping[str, date], coins: Sequence[str], config: HealthConfig, now: datetime
) -> list[HealthCheck]:
    """One check per coin: its latest daily bar is at most
    ``max_coin_bar_age_days`` old, counted on every day of the week. The
    detail moves each day, so the alert compares the coin's state only."""
    today = now.astimezone(UTC).date()
    limit = config.max_coin_bar_age_days
    checks: list[HealthCheck] = []
    for coin in coins:
        name = f"coin_freshness:{coin}"
        last = latest.get(coin)
        if last is None:
            checks.append(HealthCheck(name=name, ok=False, detail="no daily bars"))
            continue
        age = (today - last).days
        checks.append(
            HealthCheck(
                name=name,
                ok=age <= limit,
                detail=f"latest bar {last.isoformat()} ({age}d old, max {limit}d)",
                alert_key=f"{name}:{'ok' if age <= limit else 'stale'}",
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

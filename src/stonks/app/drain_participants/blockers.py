"""What a restart must never fall inside (docs/design/auto-deploy.md 12.5):
a tick or another trading job running or due soon, approved tickets waiting
for their submit window, the intraday engine, a restore. These are hard
blockers: a drain is refused, and one in progress is cancelled when one
comes due. Long jobs that run to their end (lab runs, backtests) are soft
blockers: they show in readiness so an automatic deploy waits for them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.app.drain_participants._base import BaseParticipant
from stonks.autodeploy.contract import Blocker
from stonks.core.progress import counted

TICK_JOB = "tick"
RESTORE_JOB = "backup_restore"
BACKUP_JOB = "backup"
LAB_KINDS = frozenset(
    {
        "lab_run",
        "lab_sweep",
        "studio_lab_run",
        "studio_lockbox",
        "lab_verify",
        "lab_strategy_snapshot",
        "model_retrain",
        "ideas_recheck",
    }
)


class BlockersParticipant(BaseParticipant):
    name = "blockers"

    def __init__(self, services: Any, *, clock: Any = None) -> None:
        self.services = services
        self._clock = clock or (lambda: datetime.now(UTC))

    def blockers(self) -> list[Blocker]:
        services = self.services
        settings = services.context.settings
        now = self._clock()
        out: list[Blocker] = []
        running = services.runner.store.pending([TICK_JOB, RESTORE_JOB])
        for job in running:
            if job.kind == TICK_JOB and job.status == "running":
                out.append(
                    Blocker(
                        kind="tick",
                        label="A trading run is in progress.",
                        hard=True,
                        since=job.started_at,
                    )
                )
            elif job.kind == RESTORE_JOB:
                out.append(
                    Blocker(
                        kind="restore",
                        label="A restore runs.",
                        hard=True,
                        since=job.started_at or job.created_at,
                    )
                )
        trading = services.schedule.trading_run_now()
        if trading is not None:
            out.append(Blocker(kind="tick", label=f"The trading job {trading} runs.", hard=True))
        lead = timedelta(minutes=settings.deploy.trading_lead_minutes)
        due = services.schedule.next_trading_fire(now)
        if due is not None and due[1] - now <= lead:
            out.append(
                Blocker(
                    kind="trading_due",
                    label=f"The trading job {due[0]} is due at {due[1]:%H:%M} UTC.",
                    hard=True,
                    since=now,
                )
            )
        with services.context.state() as state:
            # Approved tickets whose submit window is open or opens soon.
            approved = state.sql(
                "SELECT COUNT(*) AS n FROM order_tickets WHERE status = 'approved'"
                " AND submit_after <= ? AND expires_at > ?",
                [(now + lead).isoformat(), now.isoformat()],
            )
        if approved and int(approved[0]["n"]):
            out.append(
                Blocker(
                    kind="submit_window",
                    label=f"{counted(int(approved[0]['n']), 'approved order ticket')} in or near"
                    " their submit window.",
                    hard=True,
                )
            )
        if settings.engine.enabled:
            from stonks.engine.control import EngineControl
            from stonks.engine.settings import control_dir_for

            if EngineControl(control_dir_for(settings.engine, settings.state.path)).running():
                out.append(Blocker(kind="engine", label="The intraday engine runs.", hard=True))
        return out

    def soft_blockers(self) -> list[Blocker]:
        """Long jobs an automatic deploy waits for (Deploy now drains anyway)."""
        out: list[Blocker] = []
        for job, policy, _c in self.services.runner.running_local():
            if job.kind in (TICK_JOB, RESTORE_JOB) or policy != "wait":
                continue
            if job.kind == BACKUP_JOB:
                kind = "backup"
            elif job.kind in LAB_KINDS:
                kind = "lab_run"
            else:
                kind = "job"
            out.append(
                Blocker(
                    kind=kind,  # type: ignore[arg-type]
                    label=f"{job.kind.replace('_', ' ')} {job.id[-6:]} is running.",
                    since=job.started_at,
                )
            )
        return out


def build(services: Any) -> BlockersParticipant:
    return BlockersParticipant(services)

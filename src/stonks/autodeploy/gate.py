"""The health gate after a swap (REQ-OPS-CD-20).

It passes only when the new release answers ``/api/health`` 200 within 60 s
of ``serve`` starting (the ``db init`` time before it has its own limit),
reports the new sha with every migration of the release applied, and stays
healthy for 2 minutes with no restart by the launcher.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from stonks.autodeploy.app_client import AppClient, AppRefused, AppUnavailable
from stonks.autodeploy.contract import LauncherStatus, ReleasePointer
from stonks.autodeploy.system import Clock


@dataclass
class GateResult:
    ok: bool
    reason: str | None = None
    #: The release may have changed a store: it has migrations its
    #: predecessor did not, and the launcher reached ``db init``.
    migrations_applied: bool = False
    healthy_at: datetime | None = None
    #: A rollback found the previous release already serving and healthy:
    #: only the pointers moved, the app was not drained or restarted.
    already_serving: bool = False


def new_migrations(release: ReleasePointer, previous: ReleasePointer | None) -> set[str]:
    have = previous.migrations.all() if previous is not None else set()
    return release.migrations.all() - have


class HealthGate:
    def __init__(
        self,
        *,
        app: AppClient,
        clock: Clock,
        launcher,  # () -> LauncherStatus | None
        db_init_timeout_s: int = 600,
        health_timeout_s: int = 60,
        stable_s: int = 120,
        poll_s: float = 2.0,
    ) -> None:
        self.app = app
        self.clock = clock
        self._launcher = launcher
        self.db_init_timeout = db_init_timeout_s
        self.health_timeout = health_timeout_s
        self.stable = stable_s
        self.poll = poll_s

    def run(
        self,
        release: ReleasePointer,
        previous: ReleasePointer | None,
        *,
        baseline_starts: int | None,
    ) -> GateResult:
        pending = new_migrations(release, previous)
        reached_init = False

        def result(ok: bool, reason: str | None = None, at: datetime | None = None) -> GateResult:
            return GateResult(ok, reason, bool(pending) and reached_init, at)

        # 1. The launcher starts this release: db init, then serve.
        waited = 0.0
        serving: LauncherStatus | None = None
        while True:
            status: LauncherStatus | None = self._launcher()
            fresh = (
                status is not None
                and status.sha == release.sha
                and (baseline_starts is None or status.start_count > baseline_starts)
            )
            if status is None and baseline_starts is None:
                # No launcher status file (the one-shot script): health only.
                reached_init = True
                break
            if fresh and status is not None:
                if status.phase in ("db_init", "serving", "exited", "backoff"):
                    reached_init = True
                if status.phase == "serving":
                    serving = status
                    break
                if status.phase in ("exited", "backoff") and status.last_exit_code not in (None, 0):
                    return result(
                        False,
                        f"the release exited with code {status.last_exit_code} while starting",
                    )
            if waited >= self.db_init_timeout:
                return result(
                    False, f"the release did not start serving within {self.db_init_timeout} s"
                )
            self.clock.sleep(self.poll)
            waited += self.poll

        # 2. /api/health 200 within the serve limit.
        limit = (
            self.health_timeout
            if serving is not None
            else self.health_timeout + self.db_init_timeout
        )
        waited = 0.0
        while not self.app.health():
            if waited >= limit:
                return result(False, f"the release did not answer /api/health within {limit} s")
            self.clock.sleep(self.poll)
            waited += self.poll
        healthy_at = self.clock.now()

        # 3. The sha and the migrations.
        try:
            ready = self.app.readiness()
        except (AppUnavailable, AppRefused) as exc:
            return result(False, f"the release did not answer readiness: {exc}")
        if ready.sha and ready.sha != release.sha:
            return result(False, f"the app reports {ready.sha[:7]}, not {release.sha[:7]}")
        if not ready.sha and serving is not None:
            # A release the launcher started always names itself.
            return result(False, f"the app does not report its version, not {release.sha[:7]}")
        clash = release.migrations.conflicts(ready.migrations)
        if clash:
            return result(False, f"the stores hold other migrations: {', '.join(clash)}")
        missing = release.migrations.all() - ready.migrations.all()
        if missing:
            return result(False, f"migrations not applied: {', '.join(sorted(missing))}")
        if pending:
            reached_init = True

        # 4. Healthy for the stable period, with no restart.
        starts = serving.start_count if serving is not None else None
        waited = 0.0
        while waited < self.stable:
            self.clock.sleep(min(10.0, self.stable - waited))
            waited += min(10.0, self.stable - waited)
            if not self.app.health():
                return result(False, "the release stopped answering /api/health after it started")
            if starts is not None:
                now_status = self._launcher()
                if now_status is not None and now_status.start_count != starts:
                    return result(False, "the release crashed and was started again")
        return result(True, None, healthy_at)

"""Prepare for restart: the graceful drain every restart uses
(docs/design/auto-deploy.md section 12, REQ-OPS-CD-42 to CD-62).

Owner rule: a deploy, and any other restart, loses nothing that runs. The
drain gets every block to a safe point **before** the process ends, and the
next start **keeps and resumes** what was held or parked instead of failing
it.

The :class:`DrainController` keeps the state (in ``app_drain``, so a crash
while draining shows at the next start) and asks **participants**, one per
block, discovered from :mod:`stonks.app.drain_participants`. A participant
can hold a hard blocker (a tick running or due, a submit window, the
intraday engine, a restore): the drain is then refused, or cancelled when
the blocker comes due while it drains.

States: ``draining`` until every participant is quiet, then ``drained``;
``exiting`` once the exit was asked (``stonks serve`` then returns exit
code 75 through the normal shutdown, nothing is killed); ``cancelled`` and
``expired`` lift the drain and start what it held; ``refused`` when a hard
blocker stopped it from starting.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

from stonks.app.errors import ConflictError, ValidationError
from stonks.autodeploy.contract import (
    AWAIT_RELEASE_ENV,
    FORCE_PHRASE,
    Blocker,
    DrainItem,
    DrainOrigin,
    DrainRequest,
    DrainStateName,
    DrainStatus,
    Readiness,
    ResumeItem,
    ResumeReport,
)
from stonks.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.services import Services

__all__ = [
    "ACTIVE_STATES",
    "DrainController",
    "DrainRefused",
    "Participant",
    "set_exit_hook",
]

_log = get_logger("stonks.app.drain")

#: A drain in one of these states holds work.
ACTIVE_STATES: frozenset[str] = frozenset({"draining", "drained", "exiting"})
#: How long a start waits for the deployer's word before it resumes held
#: and parked work by itself (REQ-OPS-CD-62).
AWAIT_RELEASE_SECONDS = 300.0
#: Force waits this long for parked and cancelled work, then exits.
FORCE_GRACE_SECONDS = 60.0

#: Set by ``stonks serve``: asks uvicorn to stop, so the normal lifespan
#: shutdown runs and the process returns exit code 75.
_EXIT_HOOK: Callable[[], None] | None = None


def set_exit_hook(hook: Callable[[], None] | None) -> None:
    global _EXIT_HOOK
    _EXIT_HOOK = hook


def exit_hook_set() -> bool:
    """True inside ``stonks serve``, which can leave by itself."""
    return _EXIT_HOOK is not None


class Participant(Protocol):
    """One block's part in a drain (``app/drain_participants/<name>.py``)."""

    name: str

    def blockers(self) -> list[Blocker]:
        """Hard blockers now: a drain cannot start, and one draining is
        cancelled. Soft ones (``hard=False``) only show in readiness."""
        ...

    def begin(self, drain: DrainStatus, *, long_jobs: Literal["wait", "checkpoint"]) -> None:
        """Stop starting new work and ask running work to reach a safe point."""
        ...

    def items(self, drain: DrainStatus) -> list[DrainItem]:
        """What it waits for (``busy``), holds and parked now."""
        ...

    def lift(self) -> None:
        """The drain was cancelled or expired: start what was held.

        A part may also have ``resume()``: called once after a start, when
        the app may go on with what the restart paused."""
        ...


class DrainRefused(ConflictError):
    """A hard blocker refuses the drain; ``status`` names it."""

    def __init__(self, message: str, status: DrainStatus) -> None:
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _parse(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


class DrainController:
    def __init__(
        self,
        services: Services,
        *,
        participants: list[Participant] | None = None,
        clock: Callable[[], datetime] = _now,
        poll_seconds: float = 1.0,
        await_release_seconds: float = AWAIT_RELEASE_SECONDS,
        force_grace_seconds: float = FORCE_GRACE_SECONDS,
    ) -> None:
        self._services = services
        self._ctx = services.context
        self._participants = participants
        self._clock = clock
        self.poll_seconds = poll_seconds
        self.await_release_seconds = await_release_seconds
        self.force_grace_seconds = force_grace_seconds
        self._guard = threading.RLock()
        self._monitor: threading.Thread | None = None
        self._wake = threading.Event()
        self._released = threading.Event()
        self._resume_thread: threading.Thread | None = None
        self._resume_report: ResumeReport | None = None
        self._force_at: datetime | None = None
        #: Hard blocker kinds an admin drained past with a reason (DEP-17),
        #: for the drain in progress only.
        self._overridden: frozenset[str] = frozenset()
        #: The drain the app leaves by itself once it is drained (a restart
        #: asked from the console or ``stonks ops restart``): nobody has to
        #: keep a page or a shell open for it.
        self._exit_after: str | None = None
        #: Tests set their own; ``None`` uses the one ``stonks serve`` set.
        self.exit_hook: Callable[[], None] | None = None
        self.exit_requested = threading.Event()

    # ---- participants --------------------------------------------------------------

    @property
    def participants(self) -> list[Participant]:
        if self._participants is None:
            from stonks.app.drain_participants import build_participants

            self._participants = build_participants(self._services)
        return self._participants

    def blockers(self, *, hard_only: bool = True) -> list[Blocker]:
        out: list[Blocker] = []
        for part in self.participants:
            try:
                found = part.blockers()
            except Exception as exc:  # a check that fails blocks, to be safe
                _log.warning("drain.blocker_check_failed", participant=part.name, error=str(exc))
                found = [
                    Blocker(
                        kind="other",
                        label=f"The {part.name} check failed: {type(exc).__name__}",
                        hard=True,
                    )
                ]
            out.extend(b for b in found if b.hard or not hard_only)
        return out

    def _hard_now(self) -> list[Blocker]:
        """The hard blockers that hold the drain in progress: the ones an
        admin overrode when it started are left out."""
        return [b for b in self.blockers() if b.kind not in self._overridden]

    def _override(self, drain_id: str, actor: str, reason: str, blockers: list[Blocker]) -> None:
        """Record an admin's drain past hard blockers (REQ-OPS-DEP-17)."""
        from stonks.accounts.audit import AuditLog

        self._overridden = frozenset(b.kind for b in blockers)
        with self._ctx.state() as state:
            AuditLog(state).record(
                actor,
                "app.drain_override",
                "drain",
                drain_id,
                details={
                    "reason": reason,
                    "blockers": [b.model_dump(mode="json") for b in blockers],
                },
            )
        _log.warning(
            "drain.override", drain_id=drain_id, actor=actor, kinds=sorted(self._overridden)
        )

    # ---- the state row -------------------------------------------------------------

    def _row(self, drain_id: str | None = None) -> Any:
        with self._ctx.state() as state:
            if drain_id is not None:
                rows = state.sql("SELECT * FROM app_drain WHERE id = ?", [drain_id])
            else:
                rows = state.sql(
                    "SELECT * FROM app_drain ORDER BY started_at DESC, rowid DESC LIMIT 1"
                )
        return rows[0] if rows else None

    def _active_row(self) -> Any:
        row = self._row()
        return row if row is not None and row["state"] in ACTIVE_STATES else None

    def _set_state(self, drain_id: str, state_name: DrainStateName, **extra: Any) -> None:
        sets = ["state = ?"]
        params: list[Any] = [state_name]
        for key, value in extra.items():
            sets.append(f"{key} = ?")
            params.append(value)
        if state_name in ("cancelled", "expired", "refused", "exited"):
            sets.append("ended_at = COALESCE(ended_at, ?)")
            params.append(_iso(self._clock()))
        with self._ctx.state() as state:
            state.execute(
                f"UPDATE app_drain SET {', '.join(sets)} WHERE id = ?", [*params, drain_id]
            )

    def _status(self, row: Any, *, items: list[DrainItem] | None = None) -> DrainStatus:
        blockers_json = row["manifest_json"] if row["state"] == "refused" else None
        status = DrainStatus(
            id=row["id"],
            state=row["state"],
            origin=row["origin"],
            reason=row["reason"],
            deploy_id=row["deploy_id"],
            started_at=_parse(row["started_at"]),  # type: ignore[arg-type]
            deadline_at=_parse(row["deadline_at"]),  # type: ignore[arg-type]
            expires_at=_parse(row["expires_at"]),  # type: ignore[arg-type]
            force=bool(row["force"]),
            ended_at=_parse(row["ended_at"]),
        )
        if blockers_json:
            with contextlib.suppress(ValueError, TypeError):
                status.blockers = [Blocker.model_validate(b) for b in json.loads(blockers_json)]
        if items is not None:
            status.items = items
        elif row["state"] not in ACTIVE_STATES and row["state"] != "refused":
            status.items = _items_from(row["manifest_json"])
        return status

    def _items(self, status: DrainStatus) -> list[DrainItem]:
        out: list[DrainItem] = []
        for part in self.participants:
            try:
                out.extend(part.items(status))
            except Exception as exc:  # a participant that cannot tell is busy
                _log.warning("drain.items_failed", participant=part.name, error=str(exc))
                out.append(
                    DrainItem(
                        participant=part.name,
                        kind=part.name,
                        label=f"{part.name} did not answer",
                        state="busy",
                    )
                )
        return out

    # ---- requests ------------------------------------------------------------------

    def status(self) -> DrainStatus | None:
        """The drain now (with live items), or the last one."""
        with self._guard:
            self._evaluate()
            row = self._row()
            if row is None:
                return None
            if row["state"] in ACTIVE_STATES:
                status = self._status(row)
                status.items = self._items(status)
                return status
            return self._status(row)

    def start(
        self, request: DrainRequest, *, actor: str, exit_when_drained: bool = False
    ) -> DrainStatus:
        """Begin a drain (REQ-OPS-CD-42). Idempotent while one runs.
        :class:`DrainRefused` when a hard blocker holds now.

        ``exit_when_drained`` makes it a restart: once drained the app exits
        by itself and its launcher starts it again (REQ-OPS-CD-55). A
        deploy's drain is never turned into one, the deployer exits it."""
        if exit_when_drained and self._hook() is None:
            raise ConflictError("this server cannot restart by itself (not run by stonks serve)")
        with self._guard:
            self._evaluate()
            active = self._active_row()
            if active is not None:
                if exit_when_drained:
                    self._leave_when_drained(active, actor, request.reason)
                status = self._status(active)
                status.items = self._items(status)
                return status
            now = self._clock()
            cfg = self._ctx.settings.deploy
            long_jobs = request.long_jobs or cfg.long_jobs
            given = request.model_fields_set
            deadline_s = request.deadline_s if "deadline_s" in given else cfg.drain_max_minutes * 60
            expiry_s = request.expiry_s if "expiry_s" in given else cfg.drain_expiry_minutes * 60
            drain_id = f"drn_{uuid.uuid4().hex[:16]}"
            blockers = self.blockers()
            override = (request.override_reason or "").strip()
            if blockers and override:
                self._override(drain_id, actor, override, blockers)
                blockers = []
            else:
                self._overridden = frozenset()
            state_name: DrainStateName = "refused" if blockers else "draining"
            with self._ctx.state() as state:
                state.execute(
                    "INSERT INTO app_drain (id, requested_by, reason, origin, deploy_id,"
                    " started_at, deadline_at, expires_at, state, long_jobs, manifest_json,"
                    " ended_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        drain_id,
                        actor,
                        request.reason,
                        request.origin,
                        request.deploy_id,
                        _iso(now),
                        _iso(now + timedelta(seconds=deadline_s)),
                        _iso(now + timedelta(seconds=expiry_s)),
                        state_name,
                        long_jobs,
                        json.dumps([b.model_dump(mode="json") for b in blockers])
                        if blockers
                        else "[]",
                        _iso(now) if blockers else None,
                    ],
                )
            row = self._row(drain_id)
            status = self._status(row)
            if blockers:
                _log.info("drain.refused", drain_id=drain_id, blockers=[b.label for b in blockers])
                raise DrainRefused("cannot prepare for a restart now: " + _labels(blockers), status)
            _log.info(
                "drain.started",
                drain_id=drain_id,
                origin=request.origin,
                actor=actor,
                deploy_id=request.deploy_id,
            )
            for part in self.participants:
                try:
                    part.begin(status, long_jobs=long_jobs)  # type: ignore[arg-type]
                except Exception as exc:
                    _log.error("drain.begin_failed", participant=part.name, error=str(exc))
            if exit_when_drained:
                self._leave_when_drained(row, actor, request.reason)
            self._start_monitor()
            self._evaluate()
            return self.status() or status

    def _hook(self) -> Callable[[], None] | None:
        return self.exit_hook or _EXIT_HOOK

    def _leave_when_drained(self, row: Any, actor: str, reason: str) -> None:
        """Exit this drain by itself once drained, and audit who asked."""
        if row["origin"] == "deploy":
            raise ConflictError("an update is already restarting the app")
        if self._exit_after == row["id"]:
            return
        self._exit_after = row["id"]
        self._audit(actor, "app.restart", row["id"], reason)

    def _audit(self, actor: str, action: str, drain_id: str, reason: str) -> None:
        from stonks.accounts.audit import AuditLog

        with self._ctx.state() as state:
            AuditLog(state).record(actor, action, "drain", drain_id, details={"reason": reason})

    def cancel(self, reason: str) -> DrainStatus:
        with self._guard:
            row = self._active_row()
            if row is None:
                raise ConflictError("no drain to cancel")
            if row["state"] == "exiting":
                # Never lift a drain the app is already leaving (finding 7).
                raise ConflictError("the app is exiting for a restart; it cannot be undrained")
            self._lift(row["id"], "cancelled", reason)
            return self._status(self._row(row["id"]))

    def exit(self) -> DrainStatus:
        """Only from ``drained``: the app leaves through its normal shutdown
        and ``stonks serve`` returns exit code 75 (REQ-OPS-CD-54)."""
        with self._guard:
            self._evaluate()
            row = self._active_row()
            if row is None or row["state"] != "drained":
                state_name = row["state"] if row is not None else "none"
                raise ConflictError(f"the app exits only when drained (it is {state_name})")
            hook = self._hook()
            if hook is None:
                raise ConflictError("this server cannot exit by itself (not run by stonks serve)")
            # The manifest as it is now: jobs held after the drain finished
            # (asked for while drained) are reported after the start too.
            status = self._status(row)
            manifest = json.dumps([i.model_dump(mode="json") for i in self._items(status)])
            self._set_state(row["id"], "exiting", manifest_json=manifest)
            self.exit_requested.set()
            _log.info("drain.exit_requested", drain_id=row["id"])
            hook()
            return self._status(self._row(row["id"]))

    def end_session(self, reason: str) -> DrainStatus | None:
        """Windows is ending the session (REQ-OPS-CD-61): whatever state the
        drain reached, save the restart manifest and leave. Jobs still
        running end ``interrupted`` with ``reason``, the rest resume after
        the next start, and nothing is recorded as a crash."""
        status: DrainStatus | None = None
        with self._guard:
            self._evaluate()
            row = self._active_row()
            if row is not None:
                status = self._status(row)
                manifest = json.dumps([i.model_dump(mode="json") for i in self._items(status)])
                self._set_state(row["id"], "exiting", manifest_json=manifest)
                self.exit_requested.set()
        try:
            stopped = self._services.runner.store.interrupt_running(reason)
        except Exception as exc:  # the stop goes on; the next start closes them
            _log.error("drain.session_end_jobs_failed", error=str(exc))
            stopped = 0
        _log.warning(
            "drain.session_end", drain_id=row["id"] if row is not None else None, jobs=stopped
        )
        hook = self._hook()
        if hook is not None:
            hook()
        return None if row is None else self._status(self._row(row["id"]))

    def force(self, reason: str, phrase: str, *, actor: str) -> DrainStatus:
        """Console Force (REQ-OPS-CD-56): park what can park, ask long jobs
        to stop, then exit after a short grace (a deploy's drain is left to
        the deployer). Refused while trading runs."""
        if phrase.strip() != FORCE_PHRASE:
            raise ValidationError(f"type {FORCE_PHRASE!r} to force the restart")
        if not reason.strip():
            raise ValidationError("give a reason")
        with self._guard:
            hard = self._hard_now()
            if hard:
                raise ConflictError("Force is refused now: " + _labels(hard))
            row = self._active_row()
            if row is None:
                raise ConflictError("prepare for restart first")
            self._services.runner.request_park(long_jobs="checkpoint")
            self._force_at = self._clock()
            with self._ctx.state() as state:
                state.execute("UPDATE app_drain SET force = 1 WHERE id = ?", [row["id"]])
            self._audit(actor, "app.restart_force", row["id"], reason)
            if row["origin"] != "deploy" and self._hook() is not None:
                self._exit_after = row["id"]
            _log.warning("drain.forced", drain_id=row["id"], actor=actor)
            self._wake.set()
            return self._status(self._row(row["id"]))

    def release(self, deploy_id: str | None = None) -> None:
        """The deployer's gate passed: resume held and parked work now."""
        self._released.set()

    # ---- readiness (REQ-OPS-CD-9) ---------------------------------------------------------

    def readiness(self) -> Readiness:
        """What the deployer reads before it builds and before it drains:
        the running sha, the blockers (hard trading ones and soft long
        jobs), the next trading fire and the migrations both stores applied,
        by name."""
        from stonks.app.deploys import running_version
        from stonks.autodeploy.contract import RELEASE_SHA_ENV, Migrations

        blockers = self.blockers(hard_only=True)
        for part in self.participants:
            soft = getattr(part, "soft_blockers", None)
            if soft is not None:
                try:
                    blockers.extend(soft())
                except Exception as exc:
                    _log.warning("drain.soft_blockers_failed", error=str(exc))
        next_fire = None
        try:
            due = self._services.schedule.next_trading_fire()
            next_fire = due[1] if due is not None else None
        except Exception as exc:  # readiness never fails on it
            _log.warning("drain.next_fire_failed", error=str(exc))
        with self._ctx.state() as state:
            state_names = state.applied_migration_names()
        try:
            with self._ctx.lake() as lake:
                lake_names = lake.applied_migration_names()
        except Exception as exc:  # the lake busy or missing: state only
            _log.warning("drain.lake_migrations_unread", error=str(exc))
            lake_names = []
        version = running_version()
        return Readiness(
            sha=os.environ.get(RELEASE_SHA_ENV) or version.sha,
            version=version.version,
            blockers=blockers,
            next_trading_fire_at=next_fire,
            migrations=Migrations(state=state_names, lake=lake_names),
            backfill_running=self._services.backfill.running_thread(),
            drain=self.status(),
        )

    # ---- the monitor ------------------------------------------------------------------

    def _start_monitor(self) -> None:
        if self._monitor is not None and self._monitor.is_alive():
            return
        self._monitor = threading.Thread(target=self._watch, name="stonks-drain", daemon=True)
        self._monitor.start()

    def _watch(self) -> None:
        while True:
            self._wake.wait(self.poll_seconds)
            self._wake.clear()
            try:
                with self._guard:
                    active = self._evaluate()
                    self._exit_if_asked()
            except Exception as exc:  # keep watching
                _log.error("drain.watch_failed", error=str(exc))
                active = True
            if not active:
                return

    def _exit_if_asked(self) -> None:
        """Leave a drained app whose restart was asked for."""
        if self._exit_after is None:
            return
        row = self._active_row()
        if row is None or row["id"] != self._exit_after or row["state"] != "drained":
            return
        self._exit_after = None  # once: a failure leaves the drain to expire
        self.exit()

    def _evaluate(self) -> bool:
        """One look at the drain: blockers, quiet, deadline, expiry. Returns
        whether a drain is still active."""
        row = self._active_row()
        if row is None:
            return False
        if row["state"] == "exiting":
            return True
        now = self._clock()
        drain_id = row["id"]
        hard = self._hard_now()
        if hard:
            # Trading comes first: the drain is cancelled (CD-50).
            with self._ctx.state() as state:
                state.execute(
                    "UPDATE app_drain SET manifest_json = ? WHERE id = ?",
                    [json.dumps([b.model_dump(mode="json") for b in hard]), drain_id],
                )
            self._lift(drain_id, "cancelled", "a trading run is due: " + _labels(hard))
            return False
        status = self._status(row)
        if row["state"] == "drained":
            # Counted from drained: a deployer that went away never leaves
            # the app holding work (CD-10, finding 3: renewed by any call).
            expires = _parse(row["expires_at"])
            if expires is not None and now >= expires:
                self._lift(drain_id, "expired", "nobody asked the drained app to exit")
                return False
            return True
        items = self._items(status)
        busy = [i for i in items if i.state == "busy"]
        forced = self._force_at is not None and (now - self._force_at).total_seconds() >= (
            self.force_grace_seconds
        )
        if not busy or forced:
            expiry = timedelta(
                seconds=max(
                    60.0,
                    (
                        (_parse(row["expires_at"]) or now) - (_parse(row["started_at"]) or now)
                    ).total_seconds(),
                )
            )
            manifest = json.dumps([i.model_dump(mode="json") for i in items])
            with self._ctx.state() as state:
                state.execute(
                    "UPDATE app_drain SET state = 'drained', manifest_json = ?, expires_at = ?"
                    " WHERE id = ? AND state = 'draining'",
                    [manifest, _iso(now + expiry), drain_id],
                )
            _log.info("drain.drained", drain_id=drain_id, items=len(items), forced=forced)
            return True
        deadline = _parse(row["deadline_at"])
        # Force has its own short grace: the deadline never takes it back.
        if deadline is not None and now >= deadline and self._force_at is None:
            # Keep what still ran with the drain, so its ended status (and the
            # deferral the deployer records) names it, not only "expired".
            self._set_state(
                drain_id,
                "expired",
                manifest_json=json.dumps([i.model_dump(mode="json") for i in items]),
            )
            self._lift(drain_id, "expired", "still running: " + ", ".join(i.label for i in busy))
            return False
        return True

    def renew(self) -> None:
        """Push a drained app's expiry out (the deployer calls status while it
        backs up), so a long backup never lets the drain lapse (finding 3)."""
        with self._guard:
            row = self._active_row()
            if row is None or row["state"] != "drained":
                return
            started = _parse(row["started_at"]) or self._clock()
            expiry = (_parse(row["expires_at"]) or self._clock()) - started
            window = max(expiry.total_seconds(), 60.0)
            with self._ctx.state() as state:
                state.execute(
                    "UPDATE app_drain SET expires_at = ? WHERE id = ? AND state = 'drained'",
                    [_iso(self._clock() + timedelta(seconds=min(window, 3600.0))), row["id"]],
                )

    def _lift(self, drain_id: str, state_name: DrainStateName, why: str) -> None:
        self._set_state(drain_id, state_name)
        deploys = getattr(self._services, "deploys", None)
        if deploys is not None:
            deploys.clear_banner()  # the update was put off (CD-30)
        self._force_at = None
        self._overridden = frozenset()
        self._exit_after = None
        for part in self.participants:
            try:
                part.lift()
            except Exception as exc:
                _log.error("drain.lift_failed", participant=part.name, error=str(exc))
        _log.warning("drain.lifted", drain_id=drain_id, state=state_name, why=why)
        if state_name == "expired":
            self._notify_admins(
                f"Stonks did not restart: {why}. Nothing was stopped, and held work started.",
                kind="deferred",
                drain_id=drain_id,
            )

    # ---- after a start (CD-57, CD-58, CD-62) --------------------------------------------

    def recover_at_start(self) -> None:
        """At start: a drain left active by a crash is closed; the work it
        held is resumed with everything else (in :meth:`resume_after_start`)."""
        row = self._row()
        if row is None:
            return
        if row["state"] in ("draining", "drained"):
            self._set_state(row["id"], "expired")
            _log.warning("drain.recovered_unfinished", drain_id=row["id"], state=row["state"])

    def resume_after_start(self, *, background: bool = True) -> None:
        """Start held, parked and queued jobs after the app serves; when the
        deployer started this release, wait for its word first (at most
        :data:`AWAIT_RELEASE_SECONDS`)."""
        if background:
            self._resume_thread = threading.Thread(
                target=self._resume, name="stonks-drain-resume", daemon=True
            )
            self._resume_thread.start()
        else:
            self._resume()

    def _resume(self) -> None:
        try:
            awaiting = os.environ.get(AWAIT_RELEASE_ENV, "").strip()
            if awaiting:
                waited = self._released.wait(self.await_release_seconds)
                _log.info("drain.resume_released", by_deployer=waited, deploy_id=awaiting)
            started = self._services.runner.release_held()
            for part in self.participants:
                resume = getattr(part, "resume", None)
                if resume is not None:
                    try:
                        resume()
                    except Exception as exc:  # one part never holds the others
                        _log.error("drain.part_resume_failed", part=part.name, error=str(exc))
            self._resume_report = self._build_report(started)
        except Exception as exc:  # never keeps the app down
            _log.error("drain.resume_failed", error=str(exc))

    def wait_resumed(self, timeout: float | None = None) -> bool:
        thread = self._resume_thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _build_report(self, started: list[Any]) -> ResumeReport:
        row = self._last_exit_row()
        if row is None:
            return ResumeReport(drain_id=None, complete=True, items=[])
        items: list[ResumeItem] = []
        started_ids = {job.id for job in started}
        for item in _items_from(row["manifest_json"]):
            if item.state not in ("held", "parked"):
                continue
            outcome, reason = self._outcome(item, started_ids)
            items.append(
                ResumeItem(
                    kind=item.kind,
                    label=item.label,
                    paused_as=item.state,
                    outcome=outcome,
                    reason=reason,
                    job_id=item.job_id,
                )
            )
        report = ResumeReport(drain_id=row["id"], complete=True, items=items)
        self._set_state(row["id"], "exited", resume_json=report.model_dump_json())
        if items:
            self._notify_admins(_report_text(report), kind="done", drain_id=row["id"])
        return report

    def _last_exit_row(self) -> Any:
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT * FROM app_drain WHERE state = 'exiting' ORDER BY started_at DESC LIMIT 1"
            )
        return rows[0] if rows else None

    def _outcome(
        self, item: DrainItem, started_ids: set[str] | frozenset[str] = frozenset()
    ) -> tuple[Literal["resumed", "pending", "not_resumed"], str | None]:
        if item.job_id is not None and item.job_id in started_ids:
            return "resumed", None  # handed to its worker again
        if item.job_id is not None:
            try:
                job = self._services.runner.store.get(item.job_id)
            except Exception:
                return "not_resumed", "the job is gone"
            if job.status in ("running", "succeeded"):
                return "resumed", None
            if job.status == "queued":
                return "pending", "waits its turn"
            return "not_resumed", job.error or job.status
        if item.participant == "backfill":
            status = self._services.backfill.status()
            if status.running or status.state == "finished":
                return "resumed", None
            return "not_resumed", status.error or f"the backfill is {status.state}"
        return "resumed", None

    def resume_report(self) -> ResumeReport | None:
        """What the last drain paused and what resumed; ``complete`` is false
        until the app tried every item."""
        if self._resume_report is not None:
            return self._resume_report
        thread = self._resume_thread
        if thread is not None and thread.is_alive():
            return ResumeReport(drain_id=None, complete=False, items=[])
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT resume_json FROM app_drain WHERE state = 'exited' AND resume_json IS NOT NULL"
                " ORDER BY started_at DESC LIMIT 1"
            )
        if not rows:
            return None
        try:
            return ResumeReport.model_validate_json(rows[0]["resume_json"])
        except ValueError:
            return None

    def _notify_admins(self, text: str, *, kind: str, drain_id: str) -> None:
        try:
            from stonks.autodeploy.contract import DeployNotice

            self._services.deploys.system_notice(
                DeployNotice(deploy_id=f"drain-{drain_id}", kind=kind, text=text)  # type: ignore[arg-type]
            )
        except Exception as exc:  # a notice never breaks the drain
            _log.warning("drain.notice_failed", error=str(exc))


def _labels(blockers: list[Blocker]) -> str:
    return "; ".join(b.label for b in blockers)


def _items_from(manifest_json: str | None) -> list[DrainItem]:
    if not manifest_json:
        return []
    try:
        data = json.loads(manifest_json)
        return [DrainItem.model_validate(d) for d in data if isinstance(d, dict) and "state" in d]
    except (ValueError, TypeError):
        return []


def _report_text(report: ResumeReport) -> str:
    paused = ", ".join(f"{i.label}" for i in report.items)
    missing = report.not_resumed()
    tail = (
        "Resumed: all."
        if not missing
        else "Not resumed: " + "; ".join(f"{i.label} ({i.reason})" for i in missing) + "."
    )
    return f"Stonks restarted. Paused for the restart: {paused}. {tail}"


def default_request(
    origin: DrainOrigin, reason: str, *, settings: Any, deploy_id: str | None = None
) -> DrainRequest:
    cfg = settings.deploy
    return DrainRequest(
        origin=origin,
        reason=reason,
        deadline_s=cfg.drain_max_minutes * 60,
        expiry_s=cfg.drain_expiry_minutes * 60,
        deploy_id=deploy_id,
    )


def wait_until(predicate: Callable[[], bool], timeout: float, step: float = 0.05) -> bool:
    """Tests and scripts: poll ``predicate`` until true or ``timeout``."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(step)
    return predicate()

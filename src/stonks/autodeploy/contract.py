"""The contract between the deployer and the app (docs/design/auto-deploy.md
sections 8 and 12).

Both sides import this module and nothing else of each other: the files in
the deploy home (``state.json``, ``history.jsonl``, the control inbox, the
release pointers, the launcher status) and the bodies of the HTTP calls the
deployer makes to the app with its machine token. Lane B (the app) never
edits this file; a change goes through the deployer lane.

Only the standard library and pydantic are imported here, so the deployer
starts in under a second and cannot break when app code breaks.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    WrapSerializer,
    field_validator,
)

# ---- times -----------------------------------------------------------------


# The deployer imports only the standard library, pydantic and itself, so it
# keeps its own copy of ``stonks.app.serialize.UtcDatetime`` (REQ-API-CORE-13).
# No return type: Pydantic would read it as the JSON schema.
def _utc_datetime(value: Any, handler: SerializerFunctionWrapHandler):
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=UTC)  # naive times are UTC
    return handler(value)


#: A time written with its UTC offset in JSON. The Python value is unchanged.
UtcDatetime = Annotated[datetime, WrapSerializer(_utc_datetime, when_used="json")]


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


#: A time the app receives: one without an offset is read as UTC (a copy of
#: ``stonks.app.serialize.UtcInput``, REQ-API-CORE-13).
UtcInput = Annotated[datetime, AfterValidator(_as_utc)]


# ---- constants -------------------------------------------------------------

#: ``stonks serve`` returns this after a drained exit ("restart requested").
#: ``run-app.ps1`` starts the app again on it; any other non-zero code is a
#: crash (REQ-OPS-CD-54).
RESTART_EXIT_CODE = 75
#: The deployer exits with this after a self-update so the supervisor starts
#: the new copy (REQ-OPS-CD-35).
SELF_UPDATE_EXIT_CODE = 3
#: The deployer hung and ended itself: the supervisor starts it again, like
#: after a crash (``watchdog.py``).
HUNG_EXIT_CODE = 5

#: The machine token the deployer sends as ``Authorization: Bearer``. It has
#: only the ``deploy.agent`` permission. It lives in the env file, never TOML.
DEPLOY_TOKEN_ENV = "STONKS_DEPLOY_TOKEN"
#: Set by ``run-app.ps1`` on every start: the sha and folder of the release
#: the app runs from. The app reports the sha in the readiness answer.
RELEASE_SHA_ENV = "STONKS_RELEASE_SHA"
RELEASE_DIR_ENV = "STONKS_RELEASE_DIR"
#: Set by ``run-app.ps1``: the deploy home, so the app finds ``state.json``,
#: ``history.jsonl`` and the control inbox.
DEPLOY_HOME_ENV = "STONKS_DEPLOY_HOME"
#: Set to ``1`` for the rehearsal serve on a scratch data folder: the app
#: must start no scheduler, no Telegram poller, no notification delivery, no
#: backfill and no broker connection.
REHEARSAL_ENV = "STONKS_REHEARSAL"
#: Set by the deployer when it started this release: the app holds parked
#: and held work until ``POST /api/ops/drain/release`` (or 5 minutes pass,
#: REQ-OPS-CD-62). The value is the deploy id.
AWAIT_RELEASE_ENV = "STONKS_DEPLOY_AWAIT_RELEASE"

#: Typed phrases.
FORCE_PHRASE = "FORCE RESTART"
RESTORE_PHRASE = "RESTORE AND ROLL BACK"

#: Names inside the deploy home (section 5).
STATE_FILE = "state.json"
HISTORY_FILE = "history.jsonl"
JOURNAL_FILE = "journal.jsonl"
CURRENT_POINTER = "current.json"
PREVIOUS_POINTER = "previous.json"
DEPLOYER_POINTER = "deployer.json"
PAUSE_FILE = "paused.json"
ROSTER_FILE = "roster.json"
DEPLOY_LOCK = "deploy.lock"
INSTANCE_LOCK = "deployer.pid"
CONTROL_DIR = "control"
INBOX_DIR = "control/inbox"
#: The Roll back or Restart that runs now. It stays in the inbox until it is
#: answered, and never runs twice (CD-34).
CLAIM_FILE = "control/running.jsonl"
DONE_DIR = "control/done"
#: Present while the deployer swaps releases; the launcher waits (at most
#: 30 minutes) before it starts the app again.
HOLD_FILE = "control/hold"
#: Present while the app must stay stopped (failed-down); the launcher waits
#: without a time limit.
STOP_FILE = "control/stop"
#: Written by ``run-app.ps1``: what the launcher is doing.
LAUNCHER_FILE = "control/launcher.json"
#: Non-secret environment for the app, written by the deployer from
#: ``deploy.toml`` and read by ``run-app.ps1``.
APP_ENV_FILE = "bin/app-env.json"
OUTBOX_DIR = "outbox"
#: Audit records of commands run on the PC while the app was down.
AUDIT_OUTBOX_DIR = "audit-outbox"
RELEASES_DIR = "releases"
#: Written inside each release folder.
RELEASE_INFO_FILE = "RELEASE.json"
#: ``previous.json`` may name the dev checkout before the first deploy.
DEVCHECKOUT_SHA = "devcheckout"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---- deploy state and history (section 8) ----------------------------------

DeployResult = Literal[
    "deployed",
    "rolled_back",
    "failed_down",
    "deferred",
    "skipped",
    "superseded",
    "no_runtime_change",
    "aborted",
]

DeployPhase = Literal[
    "idle",
    "waiting_checks",
    "quiet",
    "deferred",
    "building",
    "rehearsing",
    "draining",
    "backing_up",
    "swapping",
    "gate",
    "rolling_back",
    "failed_down",
]

BlockerKind = Literal[
    "paused",
    "lock",
    "memory",
    "disk",
    "tick",
    "trading_due",
    "submit_window",
    "engine",
    "backup",
    "restore",
    "lab_run",
    "job",
    "app_unavailable",
    "github",
    "drain",
    "config",
    "other",
]

Trigger = Literal["auto", "manual"]


class Blocker(_Model):
    kind: BlockerKind
    #: A plain sentence for the Deploys view ("lab run 'Momentum' is running").
    label: str
    since: UtcDatetime | None = None
    #: A hard blocker (trading) cannot be skipped with Deploy now.
    hard: bool = False


class CommitRef(_Model):
    sha: str
    pr: int | None = None
    title: str | None = None


class RunningRelease(_Model):
    sha: str
    since: UtcDatetime | None = None
    pr: int | None = None
    title: str | None = None


class PauseInfo(_Model):
    by: str
    reason: str
    at: UtcDatetime


SelfUpdateResult = Literal["updated", "not_needed", "skipped", "failed"]


class SelfUpdateRecord(_Model):
    """One self-update decision (REQ-OPS-CD-35, CD-63): after a deploy, or
    when the deployer catches up with the running release."""

    at: UtcDatetime
    from_sha: str | None = None
    to_sha: str
    result: SelfUpdateResult
    #: Why it was skipped or failed, in a plain sentence.
    reason: str | None = None


class SelfUpdateStatus(_Model):
    """``selfupdate.json``: the latest decision and the last real update."""

    last: SelfUpdateRecord | None = None
    last_updated_at: datetime | None = None


class DeployerInfo(_Model):
    #: The commit the running deployer process was built from.
    sha: str | None = None
    pid: int | None = None
    #: When this deployer process started.
    started_at: UtcDatetime | None = None
    #: What ``deployer.json`` names now, when it differs from ``sha``: the
    #: supervisor starts it the next time this deployer exits.
    pointer_sha: str | None = None
    last_update: SelfUpdateRecord | None = None
    #: When the deployer last moved onto a new copy of itself.
    last_updated_at: UtcDatetime | None = None
    #: Set while the deployer runs older code than the app and the
    #: deployer's own code changed in between (REQ-OPS-CD-63).
    warning: str | None = None


class DeployState(_Model):
    """``state.json``: written by the deployer after every loop pass."""

    phase: DeployPhase = "idle"
    deploy_id: str | None = None
    target: CommitRef | None = None
    running: RunningRelease | None = None
    blockers: list[Blocker] = Field(default_factory=list)
    paused: PauseInfo | None = None
    #: Heads seen and not yet deployed, oldest first.
    waiting: list[CommitRef] = Field(default_factory=list)
    #: The check names and their state for the target ("test": "success").
    checks: dict[str, str] = Field(default_factory=dict)
    #: "installer update waiting" (section 9).
    installer_update_waiting: bool = False
    #: The latest GitHub problem ("GitHub unreachable since 10:02").
    github_problem: str | None = None
    updated_at: UtcDatetime
    deployer: DeployerInfo = Field(default_factory=DeployerInfo)


class HistoryRecord(_Model):
    """One line of ``history.jsonl`` per finished deploy attempt (CD-25)."""

    id: str
    sha: str
    pr: int | None = None
    title: str | None = None
    trigger: Trigger = "auto"
    actor: str | None = None
    #: When the commit landed on main (for the DORA lead time, CD-38).
    merged_at: UtcDatetime | None = None
    started_at: UtcDatetime
    ended_at: UtcDatetime
    duration_s: float = 0.0
    downtime_s: float | None = None
    result: DeployResult
    reason: str | None = None
    backup_id: str | None = None
    migrations_applied: bool = False
    #: The release that ran before (for rollbacks and the DORA restore time).
    from_sha: str | None = None
    #: A restart or a manual rollback is recorded too, but is not a deploy
    #: for the DORA figures.
    kind: Literal["deploy", "restart", "rollback"] = "deploy"


# ---- control inbox (section 8) ----------------------------------------------

ControlAction = Literal["pause", "resume", "deploy_now", "rollback", "restart"]
ControlOutcome = Literal["done", "refused", "failed"]


class ControlCommand(_Model):
    """``control/inbox/<id>.json``, written by the app or the CLI."""

    id: str
    action: ControlAction
    actor: str
    reason: str = ""
    #: Deploy now: let ``wait`` jobs park at their checkpoint (CD-11).
    force_jobs: bool = False
    #: Deploy now or rollback: a specific sha (``None`` = newest green).
    sha: str | None = None
    at: datetime


class ControlDone(ControlCommand):
    """``control/done/<id>.json``: the command with its outcome."""

    outcome: ControlOutcome
    detail: str = ""
    done_at: datetime


# ---- release pointers --------------------------------------------------------


class Migrations(_Model):
    """Migrations by store: file stems (``"068_drain"``) or the version
    numbers the stores record (``68``). Compare with :meth:`all`, which
    keeps only the leading number of each."""

    state: list[str] = Field(default_factory=list)
    lake: list[str] = Field(default_factory=list)

    @field_validator("state", "lake", mode="before")
    @classmethod
    def _as_text(cls, value: object) -> object:
        if isinstance(value, list):
            return [str(item) for item in value]
        return value

    def all(self) -> set[str]:
        """``{"state:68", "lake:28", ...}``."""
        return {f"state:{n}" for n in _numbers(self.state)} | {
            f"lake:{n}" for n in _numbers(self.lake)
        }

    def conflicts(self, other: Migrations) -> list[str]:
        """Numbers both sides name with a different file (``068_a`` against
        ``068_b``): two branches took the same number, and the stores would
        hold a schema neither release knows (review finding 5). Bare
        numbers (an older app) never conflict."""
        out: list[str] = []
        for store, mine, theirs in (
            ("state", self.state, other.state),
            ("lake", self.lake, other.lake),
        ):
            names = {n: name for name in theirs if (n := _number(name)) is not None}
            for name in mine:
                number = _number(name)
                if number is None or number not in names:
                    continue
                other_name = names[number]
                if _named(name) and _named(other_name) and other_name != name:
                    out.append(f"{store}:{name} vs {other_name}")
        return sorted(out)


def _number(name: str) -> int | None:
    found = _numbers([name])
    return next(iter(found)) if found else None


def _named(name: str) -> bool:
    """A file stem, not a bare version number."""
    return not name.isdigit()


def _numbers(names: list[str]) -> set[int]:
    out: set[int] = set()
    for name in names:
        digits = ""
        for char in name:
            if not char.isdigit():
                break
            digits += char
        if digits:
            out.add(int(digits))
    return out


class ReleasePointer(_Model):
    """``current.json``, ``previous.json``: which release folder to run."""

    sha: str
    path: str
    migrations: Migrations = Field(default_factory=Migrations)
    pr: int | None = None
    title: str | None = None
    since: datetime | None = None
    #: Set while a deploy gates this release: ``run-app.ps1`` passes it as
    #: ``STONKS_DEPLOY_AWAIT_RELEASE`` so the app holds parked and held work
    #: until the deployer calls ``/api/ops/drain/release`` (CD-62). Cleared
    #: once the gate passed.
    await_release: str | None = None


class ReleaseInfo(_Model):
    """``RELEASE.json`` inside a release folder, written after a good build."""

    sha: str
    pr: int | None = None
    title: str | None = None
    built_at: datetime
    migrations: Migrations = Field(default_factory=Migrations)
    console_built: bool = False


class DeployerPointer(_Model):
    """``deployer.json``: the release the deployer itself runs from."""

    sha: str
    path: str
    previous: ReleasePointer | None = None


LauncherPhase = Literal["waiting_stop", "waiting_hold", "db_init", "serving", "exited", "backoff"]


class LauncherStatus(_Model):
    """``control/launcher.json``, written by ``run-app.ps1``."""

    phase: LauncherPhase
    sha: str | None = None
    #: Incremented on every start of ``stonks serve``: a change during the
    #: health gate means the app crashed and was started again.
    start_count: int = 0
    last_exit_code: int | None = None
    at: datetime


# ---- the app's readiness answer (section 8, CD-9) -----------------------------


class Readiness(_Model):
    """``GET /api/deploy/readiness`` (machine token, ``deploy.agent``)."""

    sha: str | None = None
    version: str | None = None
    blockers: list[Blocker] = Field(default_factory=list)
    next_trading_fire_at: UtcDatetime | None = None
    migrations: Migrations = Field(default_factory=Migrations)
    backfill_running: bool = False
    drain: DrainStatus | None = None


# ---- the drain (section 12) ---------------------------------------------------

#: ``signal``: a stop signal (``docker stop``, a service stop) began it
#: (REQ-OPS-DEP-32).
DrainOrigin = Literal[
    "deploy", "console", "cli", "script", "windows", "cutover", "restore", "signal"
]
#: ``exited``: the app came back after a drained exit and wrote its resume report.
DrainStateName = Literal[
    "draining", "drained", "cancelled", "expired", "exiting", "exited", "refused"
]
RestartPolicy = Literal["wait", "checkpoint", "rerun"]
DrainItemState = Literal["busy", "held", "parked", "quiet", "finished"]


class DrainRequest(_Model):
    """``POST /api/ops/drain``."""

    origin: DrainOrigin
    reason: str
    #: Lifted and deferred when not ``drained`` by then (CD-56).
    deadline_s: int = Field(default=600, ge=1)
    #: A drained app not asked to exit by then lifts the drain itself.
    expiry_s: int = Field(default=900, ge=1)
    #: The deploy that asked, when a deploy asked.
    deploy_id: str | None = None
    #: Owner's choice for ``wait`` jobs (lab-type jobs park at their next
    #: trial when ``checkpoint``, CD-49).
    long_jobs: Literal["wait", "checkpoint"] | None = None
    #: An admin's reason to drain past the hard blockers there are now
    #: (REQ-OPS-DEP-17). Audited. A deploy agent token cannot send one.
    override_reason: str | None = Field(default=None, max_length=500)


class DrainItem(_Model):
    """One thing the drain waits for, holds or parked (CD-59)."""

    participant: str
    kind: str
    label: str
    state: DrainItemState
    policy: RestartPolicy | None = None
    owner: str | None = None
    job_id: str | None = None
    since: UtcDatetime | None = None
    eta: UtcDatetime | None = None


class DrainStatus(_Model):
    """``GET /api/ops/drain`` and the answer of every drain call."""

    id: str
    state: DrainStateName
    origin: DrainOrigin
    reason: str
    deploy_id: str | None = None
    started_at: UtcDatetime
    deadline_at: UtcDatetime
    expires_at: UtcDatetime
    items: list[DrainItem] = Field(default_factory=list)
    #: Why a drain was refused or cancelled (a tick is due, ...).
    blockers: list[Blocker] = Field(default_factory=list)
    force: bool = False
    ended_at: UtcDatetime | None = None

    def busy(self) -> list[DrainItem]:
        return [item for item in self.items if item.state == "busy"]


ResumeOutcome = Literal["resumed", "pending", "not_resumed"]


class ResumeItem(_Model):
    kind: str
    label: str
    #: What happened to it at the drain: held, parked, finished.
    paused_as: DrainItemState
    outcome: ResumeOutcome
    reason: str | None = None
    job_id: str | None = None


class ResumeReport(_Model):
    """``GET /api/ops/drain/resume-report``: after a start, what the last
    drain paused and what resumed (CD-58)."""

    drain_id: str | None = None
    #: ``False`` until the app has tried every item.
    complete: bool = False
    items: list[ResumeItem] = Field(default_factory=list)

    def not_resumed(self) -> list[ResumeItem]:
        return [item for item in self.items if item.outcome == "not_resumed"]


# ---- notices, banner, roster (section 8) ---------------------------------------

NoticeKind = Literal[
    "started",
    "done",
    "deferred",
    "failed",
    "skipped",
    "rolled_back",
    "failed_down",
    "paused",
    "resumed",
    "deployer_fallback",
    "app_down",
]


class DeployNotice(_Model):
    """``POST /api/deploy/notice``: idempotent on ``(deploy_id, kind)``."""

    deploy_id: str
    kind: NoticeKind
    sha: str | None = None
    pr: int | None = None
    title: str | None = None
    reason: str | None = None
    #: The plain text the deployer would send (the app may use its own).
    text: str
    resume: ResumeReport | None = None
    #: The deployer already sent Telegram itself while the app was down:
    #: the app delivers push only.
    telegram_sent: bool = False
    critical: bool = False


class DeployAuditRecord(_Model):
    """``POST /api/deploy/audit``: an admin command run on the PC while the
    app was down. Idempotent on ``id`` (REQ-OPS-CD-23)."""

    #: The id of its ``history.jsonl`` record.
    id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._-]+$")
    action: Literal["restore_rollback"]
    #: The Windows account that typed the command.
    actor: str = Field(min_length=1, max_length=200)
    outcome: Literal["succeeded", "failed"]
    reason: str = Field(default="", max_length=2000)
    #: Why it failed.
    error: str | None = Field(default=None, max_length=2000)
    backup_id: str | None = Field(default=None, max_length=200)
    #: The release it went back to, and the one that was current before.
    sha: str | None = Field(default=None, max_length=64)
    from_sha: str | None = Field(default=None, max_length=64)
    at: UtcInput


class BannerRequest(_Model):
    """``POST /api/deploy/banner``."""

    eta_seconds: int = Field(ge=0)
    text: str | None = None


class RosterEntry(_Model):
    user_id: str
    chat_id: str


class Roster(_Model):
    """``GET /api/deploy/roster`` and ``roster.json``: admin Telegram chats."""

    admins: list[RosterEntry] = Field(default_factory=list)
    updated_at: UtcDatetime | None = None


# Readiness refers to DrainStatus, defined after it.
Readiness.model_rebuild()

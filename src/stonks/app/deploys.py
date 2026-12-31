"""Automatic deploys on the home PC, seen from the app (docs/design/auto-deploy.md
section 8, REQ-OPS-CD-25 to CD-29, CD-38, CD-39).

The deployer (``stonks-deploy``) and the app share files in the deploy home
(``[deploy] home``), so the console works while the deployer is down and the
deployer works while the app is down. Their shapes live in one module,
:mod:`stonks.autodeploy.contract`, imported by both sides:

- ``state.json``, ``history.jsonl``, ``current.json`` and ``previous.json``
  are written by the deployer and only read here;
- ``control/inbox/<id>.json`` is written here: Pause, Resume, Deploy now and
  Roll back. ``control/done/<id>.json`` is the deployer's answer.

Every read is lenient. A missing file is first use, a torn or unknown line
is skipped with a log line, so a half-written file never breaks the view.
The version the app runs comes from the release's ``RELEASE.json`` or, in
the dev checkout, from git's own files (no subprocess).

The deployer's machine token (``deploy.agent``) posts notices here; they go
to every admin through the notify router as the ``deploy`` category, at most
once per deploy and kind.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import uuid
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.app.serialize import UtcDatetime, UtcText
from stonks.auth.policy import Permission, allowed, require
from stonks.auth.principal import Principal

if TYPE_CHECKING:
    from stonks.production.health import HealthCheck

from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    DEVCHECKOUT_SHA,
    DONE_DIR,
    HISTORY_FILE,
    INBOX_DIR,
    PREVIOUS_POINTER,
    RELEASE_INFO_FILE,
    STATE_FILE,
    BannerRequest,
    ControlCommand,
    ControlDone,
    DeployAuditRecord,
    DeployNotice,
    DeployState,
    HistoryRecord,
    ReleasePointer,
    Roster,
    RosterEntry,
)
from stonks.autodeploy.history import left_by_rollback, left_by_rollback_reason
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event

_log = get_logger("stonks.app.deploys")

__all__ = [
    "DeployHome",
    "DeployService",
    "DeploysView",
    "DoraMonth",
    "VersionView",
    "dora",
    "dora_by_month",
    "notice_event",
    "read_version",
    "rollback_option",
]

#: Phases in which a deploy is under way: Deploy now and Roll back are
#: refused with the step (REQ-OPS-CD-32). Pause and Resume always go in.
BUSY_PHASES = frozenset(
    {"building", "rehearsing", "draining", "backing_up", "swapping", "gate", "rolling_back"}
)
#: Failures for the change failure rate and time to restore (DORA).
_FAILED = frozenset({"rolled_back", "failed_down"})
HISTORY_LIMIT = 50
COMMANDS_LIMIT = 20
DORA_DAYS = 30
#: A release counts as hot-fixed when the next deploy is a fix that lands
#: within this many hours (REQ-OPS-CI-13).
HOTFIX_HOURS = 24
_FIX_TITLE = re.compile(r"^\s*(hot\s*-?\s*fix|fix)\b", re.IGNORECASE)

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ReleaseRef(BaseModel):
    """A release as the console shows it: never its folder on the PC."""

    sha: str
    pr: int | None
    title: str | None
    #: When it started serving.
    since: UtcDatetime | None

    @classmethod
    def of(cls, pointer: ReleasePointer) -> ReleaseRef:
        return cls(sha=pointer.sha, pr=pointer.pr, title=pointer.title, since=pointer.since)


class DeployCommand(BaseModel):
    """A command in ``control/inbox`` (``pending``) or ``control/done``."""

    id: str
    action: str
    actor: str
    reason: str
    at: UtcDatetime
    #: ``pending`` while in the inbox; then the deployer's ``done``,
    #: ``refused`` or ``failed``.
    outcome: Literal["pending", "done", "refused", "failed"]
    detail: str | None
    done_at: UtcDatetime | None


class DoraView(BaseModel):
    """The four DORA figures over the last ``window_days`` (REQ-OPS-CD-38)."""

    window_days: int
    deploys: int
    deploys_per_week: float
    lead_time_median_s: float | None = Field(
        description="Median time from merge to running, when the history has it."
    )
    change_failure_rate: float | None = Field(
        description="Rolled back or failed-down over all real deploys, 0 to 1."
    )
    time_to_restore_median_s: float | None = Field(
        description="Median time from a failed deploy to the next good one."
    )


class DoraMonth(BaseModel):
    """The four DORA figures for one calendar month, UTC (REQ-OPS-CI-13)."""

    month: str = Field(description="YYYY-MM, by when each release finished.")
    releases: int = Field(description="Deploys that reached the app, failed ones included.")
    lead_time_median_s: float | None = Field(
        description="Median time from merge to running, when the history has it."
    )
    failed_releases: int = Field(
        description="Releases rolled back (by the gate or by hand), failed down, or hot-fixed."
    )
    change_failure_rate: float | None = Field(description="failed_releases over releases, 0 to 1.")
    time_to_restore_median_s: float | None = Field(
        description="Median time from a failed release to the deploy or rollback that fixed it."
    )


class RollbackOption(BaseModel):
    available: bool
    target: ReleaseRef | None
    #: Why it is not available, in a plain sentence; empty when it is.
    reason: str


class DeploysView(BaseModel):
    """The Deploys view for admins (REQ-OPS-CD-26). Every field is always
    present, so the console never guesses."""

    enabled: bool = Field(description="False while [deploy] home is empty or missing.")
    note: str | None = Field(description="Why automatic deploys are off, in a sentence.")
    state: DeployState | None
    deployer_stale: bool = Field(description="The deployer has not reported for a few minutes.")
    deployer_age_s: float | None
    running: ReleaseRef | None
    previous: ReleaseRef | None
    rollback: RollbackOption
    history: list[HistoryRecord]
    dora: DoraView
    commands: list[DeployCommand]


class VersionView(BaseModel):
    """What the app runs: the package version and, when known, the commit."""

    version: str
    sha: str | None = None
    short_sha: str | None = None
    pr: int | None = None
    title: str | None = None
    built_at: UtcText | None = None
    source: Literal["release", "checkout", "unknown"] = Field(
        description="release: a deployed release folder. checkout: a git checkout. "
        "unknown: neither."
    )
    data_folder: str | None = Field(
        default=None,
        description="The folder that holds the market data file. Admins only "
        "(REQ-OPS-DEP-19), null for everyone else.",
    )


class DeployCommandBody(BaseModel):
    action: Literal["pause", "resume", "deploy_now"]
    reason: Reason = Field(description="Why, kept in the audit log and the deploy history.")


class RollbackBody(BaseModel):
    reason: Reason = Field(description="Why, kept in the audit log and the deploy history.")


class BannerView(BaseModel):
    """A short notice for every signed-in user, until ``until`` (REQ-OPS-CD-30).
    The console words it itself from ``eta_seconds``; ``text`` is the
    deployer's English sentence for other readers."""

    text: str
    #: When the deployer asked for it.
    since: UtcDatetime
    #: About how long until the app goes away for the swap.
    eta_seconds: int
    until: UtcDatetime


class NoticeResult(BaseModel):
    #: False when this (deploy, kind) was sent before.
    sent: bool
    notification_ids: list[int]


class AuditResult(BaseModel):
    #: False when this record was written before.
    recorded: bool


# ---- the deploy home -----------------------------------------------------------


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class DeployHome:
    """The files in the deploy home, read leniently and written atomically."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # -- reads

    def _json(self, name: str) -> Any:
        path = self.root / name
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            _log.warning("deploys.unreadable", file=name, error=str(exc))
            return None

    def _model[M: BaseModel](self, name: str, model: type[M]) -> M | None:
        raw = self._json(name)
        if raw is None:
            return None
        try:
            return model.model_validate(raw)
        except ValidationError as exc:
            _log.warning("deploys.bad_file", file=name, error=str(exc).splitlines()[0])
            return None

    def state(self) -> DeployState | None:
        return self._model(STATE_FILE, DeployState)

    def current(self) -> ReleasePointer | None:
        return self._model(CURRENT_POINTER, ReleasePointer)

    def previous(self) -> ReleasePointer | None:
        return self._model(PREVIOUS_POINTER, ReleasePointer)

    def state_age_seconds(self, *, now: datetime) -> float | None:
        state = self.state()
        updated = _aware(state.updated_at) if state else None
        return None if updated is None else max(0.0, (now - updated).total_seconds())

    def records(self) -> list[HistoryRecord]:
        """Every readable history record, oldest first."""
        try:
            text = (self.root / HISTORY_FILE).read_text(encoding="utf-8-sig")
        except FileNotFoundError:
            return []
        except OSError as exc:
            _log.warning("deploys.unreadable", file=HISTORY_FILE, error=str(exc))
            return []
        out: list[HistoryRecord] = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                out.append(HistoryRecord.model_validate_json(line))
            except ValidationError:
                _log.warning("deploys.bad_history_line", line=number)
        return out

    def history(self, limit: int = HISTORY_LIMIT) -> list[HistoryRecord]:
        """The last ``limit`` records, newest first."""
        return list(reversed(self.records()))[:limit]

    def _folder[M: BaseModel](self, folder: str, model: type[M]) -> list[M]:
        directory = self.root / folder
        if not directory.is_dir():
            return []
        found = (self._model(f"{folder}/{p.name}", model) for p in directory.glob("*.json"))
        return [m for m in found if m is not None]

    def commands(self, limit: int = COMMANDS_LIMIT) -> list[DeployCommand]:
        """Pending and done commands, newest first."""
        done = {
            d.id: DeployCommand(
                id=d.id,
                action=d.action,
                actor=d.actor,
                reason=d.reason,
                at=d.at,
                outcome=d.outcome,
                detail=d.detail or None,
                done_at=d.done_at,
            )
            for d in self._folder(DONE_DIR, ControlDone)
        }
        pending = [
            DeployCommand(
                id=c.id,
                action=c.action,
                actor=c.actor,
                reason=c.reason,
                at=c.at,
                outcome="pending",
                detail=None,
                done_at=None,
            )
            for c in self._folder(INBOX_DIR, ControlCommand)
            if c.id not in done
        ]
        merged = [*done.values(), *pending]
        merged.sort(key=lambda c: _aware(c.at) or datetime.min.replace(tzinfo=UTC), reverse=True)
        return merged[:limit]

    # -- writes

    def check_idle_for(self, action: str) -> None:
        """Refuse Deploy now and Roll back while a deploy runs (REQ-OPS-CD-32)."""
        if action in ("pause", "resume"):
            return
        state = self.state()
        if state is not None and state.phase in BUSY_PHASES:
            raise ConflictError(
                f"An update is already running (step: {state.phase}). Try again when it ends."
            )

    def write_command(
        self,
        action: Literal["pause", "resume", "deploy_now", "rollback"],
        *,
        actor: str,
        reason: str,
        now: datetime,
    ) -> ControlCommand:
        """Drop one command in ``control/inbox``: written beside it, then
        renamed in, so the deployer never reads half a file."""
        command = ControlCommand(
            id=uuid.uuid4().hex, action=action, actor=actor, reason=reason, at=now
        )
        inbox = self.root / INBOX_DIR
        inbox.mkdir(parents=True, exist_ok=True)
        tmp = inbox.parent / f".{command.id}.tmp"
        tmp.write_text(command.model_dump_json(), encoding="utf-8")
        os.replace(tmp, inbox / f"{command.id}.json")
        return command


# ---- figures -------------------------------------------------------------------


def _is_deploy(record: HistoryRecord) -> bool:
    # Restarts and manual rollbacks are recorded too, but are not deploys.
    return getattr(record, "kind", "deploy") == "deploy"


def dora(records: Iterable[HistoryRecord], *, now: datetime, days: int = DORA_DAYS) -> DoraView:
    """Deploy frequency, lead time, change failure rate and time to restore
    over the last ``days`` (REQ-OPS-CD-38). Only deploys that changed the
    running app count: superseded, skipped, deferred, docs-only and aborted
    attempts never ran, and restarts are not deploys."""
    since = now - timedelta(days=days)
    ordered = sorted(
        (r for r in records if _is_deploy(r) and (_aware(r.ended_at) or since) > since),
        key=lambda r: _aware(r.ended_at) or since,
    )
    real = [r for r in ordered if r.result == "deployed" or r.result in _FAILED]
    deployed = [r for r in real if r.result == "deployed"]
    leads = [
        (end - merged).total_seconds()
        for r in deployed
        if (merged := _aware(r.merged_at)) and (end := _aware(r.ended_at))
    ]
    restores: list[float] = []
    failed_at: datetime | None = None
    for r in real:
        ended = _aware(r.ended_at)
        if ended is None:
            continue
        if r.result in _FAILED:
            failed_at = failed_at or ended
        elif failed_at is not None:
            restores.append((ended - failed_at).total_seconds())
            failed_at = None
    return DoraView(
        window_days=days,
        deploys=len(deployed),
        deploys_per_week=round(len(deployed) / days * 7, 2),
        lead_time_median_s=statistics.median(leads) if leads else None,
        change_failure_rate=(len(real) - len(deployed)) / len(real) if real else None,
        time_to_restore_median_s=statistics.median(restores) if restores else None,
    )


def _month(at: datetime) -> str:
    return at.strftime("%Y-%m")


def _months_between(first: str, last: str) -> list[str]:
    year, month = (int(x) for x in first.split("-"))
    out: list[str] = []
    while (key := f"{year:04d}-{month:02d}") <= last:
        out.append(key)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def dora_by_month(
    records: Iterable[HistoryRecord], *, months: int | None = None
) -> list[DoraMonth]:
    """The DORA figures per calendar month, oldest first (REQ-OPS-CI-13).

    A release is a deploy that reached the app, as in :func:`dora`. It
    failed when the gate rolled it back or it failed down, when someone
    rolled it back by hand later, or when a fix (a title starting "Fix" or
    "Hotfix") replaced it within ``HOTFIX_HOURS``. Its time to restore runs
    from when it finished to the deploy or rollback that ended the failure.
    A failure counts in the month the release finished. Months with no
    release in between show as zero. ``months`` keeps the newest ones."""
    every = list(records)
    releases = sorted(
        (
            (ended, r)
            for r in every
            if _is_deploy(r)
            and (r.result == "deployed" or r.result in _FAILED)
            and (ended := _aware(r.ended_at)) is not None
        ),
        key=lambda pair: pair[0],
    )
    if not releases:
        return []
    manual: dict[str, datetime] = {}
    for r in every:
        ended = _aware(r.ended_at)
        if r.kind == "rollback" and r.result == "rolled_back" and r.from_sha and ended:
            manual.setdefault(r.from_sha, ended)
    by_month: dict[str, dict[str, list[float]]] = {}
    for i, (ended, r) in enumerate(releases):
        bucket = by_month.setdefault(_month(ended), {"n": [], "lead": [], "failed": [], "ttr": []})
        bucket["n"].append(1)
        merged = _aware(r.merged_at)
        if r.result == "deployed" and merged is not None:
            bucket["lead"].append((ended - merged).total_seconds())
        restored: datetime | None = None
        failed = r.result in _FAILED
        if failed:
            # Restored by the next release that ran.
            restored = next((e for e, n in releases[i + 1 :] if n.result == "deployed"), None)
        elif (back := manual.get(r.sha)) is not None and back >= ended:
            failed, restored = True, back
        elif i + 1 < len(releases):
            nxt_at, nxt = releases[i + 1]
            if _FIX_TITLE.match(nxt.title or "") and nxt_at - ended <= timedelta(
                hours=HOTFIX_HOURS
            ):
                failed, restored = True, nxt_at
        if failed:
            bucket["failed"].append(1)
            if restored is not None:
                bucket["ttr"].append((restored - ended).total_seconds())
    keys = _months_between(min(by_month), max(by_month))
    if months is not None:
        keys = keys[-months:] if months > 0 else []
    out: list[DoraMonth] = []
    for key in keys:
        b = by_month.get(key, {"n": [], "lead": [], "failed": [], "ttr": []})
        n, failed_n = len(b["n"]), len(b["failed"])
        out.append(
            DoraMonth(
                month=key,
                releases=n,
                lead_time_median_s=statistics.median(b["lead"]) if b["lead"] else None,
                failed_releases=failed_n,
                change_failure_rate=failed_n / n if n else None,
                time_to_restore_median_s=statistics.median(b["ttr"]) if b["ttr"] else None,
            )
        )
    return out


def _migration_numbers(pointer: ReleasePointer) -> set[str]:
    """``{"state:68", "lake:28"}``: the leading number of each migration."""
    out: set[str] = set()
    for store in ("state", "lake"):
        for name in getattr(pointer.migrations, store, []):
            digits = "".join(c for c in str(name).split("_", 1)[0] if c.isdigit())
            if digits:
                out.add(f"{store}:{int(digits)}")
    return out


def rollback_option(
    current: ReleasePointer | None,
    previous: ReleasePointer | None,
    records: Sequence[HistoryRecord] = (),
) -> RollbackOption:
    """Roll back from the console only when the running release applied no
    migration the previous one lacks, and the previous one is not the release
    the last rollback left (REQ-OPS-CD-27, section 7). ``records``: the
    history, oldest first."""
    if previous is None:
        return RollbackOption(
            available=False,
            target=None,
            reason="There is no previous version to roll back to yet.",
        )
    target = ReleaseRef.of(previous)
    # The dev checkout before the first deploy records no migrations: going
    # back to it is the cutover's own rollback and always allowed.
    if current is not None and previous.sha != DEVCHECKOUT_SHA:
        new = sorted(_migration_numbers(current) - _migration_numbers(previous))
        if new:
            names = ", ".join(n.split(":", 1)[1] for n in new)
            return RollbackOption(
                available=False,
                target=target,
                reason=(
                    f"The running version changed the database (migration {names}), so the "
                    "previous version can't run on it. Restore the backup taken before the "
                    "update on the PC: stonks-deploy rollback --restore <backup id>."
                ),
            )
        if left_by_rollback(current, previous, reversed(records)):
            return RollbackOption(
                available=False, target=target, reason=left_by_rollback_reason(previous)
            )
    return RollbackOption(available=True, target=target, reason="")


# ---- version -------------------------------------------------------------------


def _package_version() -> str:
    try:
        return package_version("stonks")
    except PackageNotFoundError:  # pragma: no cover - a source tree without install
        return "0.0.0"


def _git_dir(root: Path) -> Path | None:
    dot = root / ".git"
    if dot.is_dir():
        return dot
    if dot.is_file():
        text = dot.read_text(encoding="utf-8").strip()
        if text.startswith("gitdir:"):
            found = Path(text.removeprefix("gitdir:").strip())
            return found if found.is_absolute() else (root / found).resolve()
    return None


def _git_sha(root: Path) -> str | None:
    """HEAD's sha from git's files: loose ref, packed ref, worktree, detached."""
    try:
        git = _git_dir(root)
        if git is None:
            return None
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head or None
        ref = head.removeprefix("ref:").strip()
        common = git
        if (git / "commondir").is_file():
            common = (git / (git / "commondir").read_text(encoding="utf-8").strip()).resolve()
        for base in (git, common):
            loose = base / ref
            if loose.is_file():
                return loose.read_text(encoding="utf-8").strip() or None
        packed = common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                sha, _, name = line.partition(" ")
                if name.strip() == ref and not line.startswith(("#", "^")):
                    return sha
    except OSError as exc:
        _log.warning("deploys.git_unreadable", error=str(exc))
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def read_version(root: Path) -> VersionView:
    """The version of the code under ``root``: ``RELEASE.json`` (a release
    folder the deployer built) first, else the git checkout's HEAD."""
    release = DeployHome(root)._json(RELEASE_INFO_FILE)
    if isinstance(release, dict) and isinstance(release.get("sha"), str):
        sha = release["sha"]
        pr = release.get("pr")
        return VersionView(
            version=_text(release.get("version")) or _package_version(),
            sha=sha,
            short_sha=sha[:7],
            pr=pr if isinstance(pr, int) else None,
            title=_text(release.get("title")),
            built_at=_text(release.get("built_at")),
            source="release",
        )
    sha = _git_sha(root)
    return VersionView(
        version=_package_version(),
        sha=sha,
        short_sha=sha[:7] if sha else None,
        source="checkout" if sha else "unknown",
    )


#: The source root: ``src/stonks/app/deploys.py`` sits three folders down.
CODE_ROOT = Path(__file__).resolve().parents[3]


@lru_cache(maxsize=1)
def running_version() -> VersionView:
    """The running process's version, read once: the code does not change
    under a running process (after cutover it runs from a release folder)."""
    return read_version(CODE_ROOT)


# ---- notices -------------------------------------------------------------------

_LEVELS: dict[str, Literal["info", "warning", "error"]] = {
    "started": "info",
    "done": "info",
    "paused": "info",
    "resumed": "info",
    "deferred": "warning",
    "skipped": "warning",
    "rolled_back": "warning",
    "deployer_fallback": "warning",
    "failed": "error",
    "failed_down": "error",
    "app_down": "error",
}


def _sentence(text: str | None) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" else f"{text}."


def notice_event(notice: DeployNotice) -> Event:
    """The ``deploy`` event for one notice, to every admin, deduplicated on
    ``(deploy_id, kind)`` (REQ-OPS-CD-29). Plain words, no host or path; the
    done notice lists what the restart paused and resumed (CD-58)."""
    ref = f"#{notice.pr}" if notice.pr else (notice.sha or "")[:7] or "the new version"
    titles = {
        "started": f"Updating Stonks to {ref}",
        "done": f"Stonks updated to {ref}",
        "deferred": f"Update to {ref} put off",
        "skipped": f"Update to {ref} skipped",
        "rolled_back": f"Update to {ref} rolled back",
        "failed": f"Update to {ref} failed",
        "failed_down": "Stonks is stopped after a failed update",
        "paused": "Automatic updates paused",
        "resumed": "Automatic updates resumed",
        "deployer_fallback": "The deployer went back to its previous copy",
        "app_down": "Stonks is not answering",
    }
    parts = [_sentence(notice.title), _sentence(notice.reason)]
    if notice.resume is not None:
        resumed = [i.label for i in notice.resume.items if i.outcome == "resumed"]
        missed = [i.label for i in notice.resume.items if i.outcome == "not_resumed"]
        if resumed:
            parts.append(f"Paused and resumed: {', '.join(resumed)}.")
        if missed:
            parts.append(f"Did not resume: {', '.join(missed)}.")
    if notice.kind == "failed_down":
        parts.append("Nothing trades until this is fixed.")
    return Event(
        category="deploy",
        level=_LEVELS.get(notice.kind, "info"),
        title=titles.get(notice.kind, "Stonks update"),
        body=" ".join(p for p in parts if p) or _sentence(notice.text),
        audience=Audience.admins(),
        urgency="high" if notice.critical or notice.kind == "failed_down" else None,
        dedupe_key=f"deploy:{notice.deploy_id}:{notice.kind}",
        deep_link="/ops/deploys",
    )


# ---- the service ---------------------------------------------------------------

Publish = Callable[[Event, bool], Any]


def _router_publish(state: Any, event: Event, telegram_sent: bool) -> Any:
    """Publish through every configured channel, or without Telegram when
    the deployer already sent it there while the app was down."""
    from stonks.notify.channels import build_channels
    from stonks.notify.router import NotificationRouter
    from stonks.notify.settings import NotifySettings

    notify = NotifySettings.from_env()
    channels = build_channels(notify)
    if telegram_sent:
        channels = {name: ch for name, ch in channels.items() if name != "telegram"}
    return NotificationRouter(state, channels, notify.outbox, secrets=notify.secrets).publish(event)


class DeployService:
    """Reads the deploy home for the console, writes the admins' commands,
    and sends the deployer's notices (REQ-OPS-CD-26 to CD-29)."""

    def __init__(
        self,
        context: AppContext,
        *,
        publish: Publish | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._publish = publish
        self._now = clock or (lambda: datetime.now(UTC))

    # -- the home

    def _home(self) -> tuple[DeployHome | None, str | None]:
        configured = self._ctx.settings.deploy.home.strip()
        if not configured:
            return None, (
                "Automatic updates are off on this server. Set [deploy] home to the "
                "deployer's folder to turn them on."
            )
        root = Path(configured).expanduser()
        if not root.is_dir():
            return None, (
                "The deploy folder set in [deploy] home was not found. Install the "
                "deployer on the PC, or fix the setting."
            )
        return DeployHome(root), None

    def _enabled_home(self) -> DeployHome:
        home, note = self._home()
        if home is None:
            raise ConflictError(note or "Automatic updates are off.")
        return home

    # -- reads

    def version(self, principal: Principal | None = None) -> VersionView:
        """The running version for everyone signed in. Admins also get the
        data folder (REQ-OPS-DEP-19)."""
        view = running_version()
        if principal is None or not allowed(principal, Permission.OPERATIONS_RUN):
            return view
        folder = Path(self._ctx.settings.lake.path).resolve().parent
        return view.model_copy(update={"data_folder": str(folder)})

    def overview(self, principal: Principal) -> DeploysView:
        require(principal, Permission.DEPLOY_MANAGE)
        now = self._now()
        home, note = self._home()
        if home is None:
            return DeploysView(
                enabled=False,
                note=note,
                state=None,
                deployer_stale=False,
                deployer_age_s=None,
                running=None,
                previous=None,
                rollback=RollbackOption(available=False, target=None, reason=note or ""),
                history=[],
                dora=dora([], now=now),
                commands=[],
            )
        settings = self._ctx.settings.deploy
        state = home.state()
        age = home.state_age_seconds(now=now)
        current = home.current()
        previous = home.previous()
        running = ReleaseRef.of(current) if current else None
        if running is None and state is not None and state.running is not None:
            r = state.running
            running = ReleaseRef(sha=r.sha, pr=r.pr, title=r.title, since=r.since)
        records = home.records()
        rollback = rollback_option(current, previous, records)
        if rollback.available and state is not None and state.phase in BUSY_PHASES:
            rollback = rollback.model_copy(
                update={
                    "available": False,
                    "reason": f"An update is running (step: {state.phase}).",
                }
            )
        return DeploysView(
            enabled=True,
            note=None,
            state=state,
            deployer_stale=age is None or age > settings.deployer_stale_minutes * 60,
            deployer_age_s=age,
            running=running,
            previous=ReleaseRef.of(previous) if previous else None,
            rollback=rollback,
            history=home.history(),
            dora=dora(records, now=now),
            commands=home.commands(),
        )

    def health_check(self) -> HealthCheck | None:
        """The ``deploys`` check (REQ-OPS-CD-39) for ``stonks health`` and
        the Health page: a warning while :meth:`health_warnings` finds a
        problem. None while automatic deploys are off. A deploy home that
        can't be read is a warning too, never a crash."""
        from stonks.production.health import HealthCheck

        try:
            problems = self.health_warnings()
        except Exception as exc:  # a broken deploy home never breaks health
            problems = [f"the deploy folder could not be read ({type(exc).__name__})"]
        if problems is None:
            return None
        if not problems:
            return HealthCheck(name="deploys", ok=True, detail="ok")
        return HealthCheck(name="deploys", ok=False, detail="; ".join(problems), warning=True)

    def health_warnings(self) -> list[str] | None:
        """Sentences for ``stonks health`` and the Health page (REQ-OPS-CD-39):
        failed-down, deferred or skipped for too long, the deployer silent.
        None while automatic deploys are off (no check at all)."""
        home, _ = self._home()
        if home is None:
            return None
        settings = self._ctx.settings.deploy
        now = self._now()
        out: list[str] = []
        state = home.state()
        age = home.state_age_seconds(now=now)
        if state is not None and state.phase == "failed_down":
            out.append("Stonks is stopped after a failed update; see Operations, Deploys.")
        if age is not None and age > settings.health_deployer_minutes * 60:
            out.append(
                f"The deployer has not reported for {int(age // 60)} minutes; updates are "
                "not being installed."
            )
        history = [r for r in home.history() if _is_deploy(r)]
        if history and history[0].result in ("deferred", "skipped"):
            first = history[0]
            for record in history:
                if record.result not in ("deferred", "skipped"):
                    break
                first = record
            started = _aware(first.started_at)
            if started is not None and now - started > timedelta(
                hours=settings.health_waiting_hours
            ):
                latest = history[0]
                out.append(
                    f"No update has been installed for over {settings.health_waiting_hours} "
                    f"hours: the last one was {latest.result} ({latest.reason or 'no reason'})."
                )
        return out

    # -- commands

    def command(self, principal: Principal, body: DeployCommandBody) -> DeployCommand:
        """Pause, Resume or Deploy now: one inbox file and one audit row."""
        require(principal, Permission.DEPLOY_MANAGE)
        return self._send(principal, body.action, body.reason)

    def rollback(self, principal: Principal, body: RollbackBody) -> DeployCommand:
        """Roll back to the previous release (REQ-OPS-CD-27). Needs a fresh
        second factor, and is refused when a migration ran since."""
        require(principal, Permission.DEPLOY_ROLLBACK)
        home = self._enabled_home()
        option = rollback_option(home.current(), home.previous(), home.records())
        if not option.available:
            raise ConflictError(option.reason)
        return self._send(principal, "rollback", body.reason)

    def _send(
        self,
        principal: Principal,
        action: Literal["pause", "resume", "deploy_now", "rollback"],
        reason: str,
    ) -> DeployCommand:
        from stonks.accounts.audit import AuditLog

        home = self._enabled_home()
        home.check_idle_for(action)
        command = home.write_command(action, actor=principal.actor, reason=reason, now=self._now())
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor,
                f"deploy.{action}",
                "deploy",
                command.id,
                details={"reason": reason},
            )
        _log.info("deploys.command", action=action, command_id=command.id, actor=principal.actor)
        return DeployCommand(
            id=command.id,
            action=command.action,
            actor=command.actor,
            reason=command.reason,
            at=command.at,
            outcome="pending",
            detail=None,
            done_at=None,
        )

    # -- the deployer's calls

    def notice(self, principal: Principal, notice: DeployNotice) -> NoticeResult:
        """Send one deploy notice to every admin, once per (deploy, kind).
        When the deployer already sent Telegram while the app was down, the
        app delivers the rest (push, the feed) only."""
        require(principal, Permission.DEPLOY_AGENT)
        return self.system_notice(notice)

    def system_notice(self, notice: DeployNotice) -> NoticeResult:
        """The app's own restart notices (a drain lifted, what resumed)."""
        event = notice_event(notice)
        with self._ctx.state() as state:
            seen = state.sql(
                "SELECT 1 FROM alerts WHERE category = 'deploy' AND dedupe_key = ? LIMIT 1",
                [event.dedupe_key],
            )
            if seen:
                return NoticeResult(sent=False, notification_ids=[])
            if self._publish is not None:
                result = self._publish(event, notice.telegram_sent)
            else:
                result = _router_publish(state, event, notice.telegram_sent)
        ids = [int(i) for i in getattr(result, "notification_ids", ()) or ()]
        return NoticeResult(sent=True, notification_ids=ids)

    def record_audit(self, principal: Principal, record: DeployAuditRecord) -> AuditResult:
        """One ``audit_log`` row for an admin command run on the PC while the
        app was down (REQ-OPS-CD-23), once per record. The actor is always
        the shell account: the machine token cannot name a person."""
        from stonks.accounts.audit import AuditLog

        require(principal, Permission.DEPLOY_AGENT)
        action = f"deploy.{record.action}"
        with self._ctx.state() as state, state.transaction():
            if state.sql(
                "SELECT 1 FROM audit_log WHERE action = ? AND target_kind = 'deploy'"
                " AND target_id = ? LIMIT 1",
                [action, record.id],
            ):
                return AuditResult(recorded=False)
            AuditLog(state).record(
                f"cli:{record.actor}",
                action,
                "deploy",
                record.id,
                details=record.model_dump(
                    mode="json", exclude={"id", "action", "actor"}, exclude_none=True
                ),
            )
        _log.info("deploys.audited", action=action, record_id=record.id, outcome=record.outcome)
        return AuditResult(recorded=True)

    def set_banner(self, principal: Principal, body: BannerRequest) -> BannerView:
        """The deployer's "Stonks is updating" banner for signed-in users
        (REQ-OPS-CD-30): shown until the swap is over."""
        require(principal, Permission.APP_RESTART)
        text = body.text or "Stonks is updating. It will be back in a minute or two."
        now = self._now()
        until = now + timedelta(seconds=body.eta_seconds + 300)
        self._banner = BannerView(text=text, since=now, eta_seconds=body.eta_seconds, until=until)
        return self._banner

    def banner(self) -> BannerView | None:
        banner = getattr(self, "_banner", None)
        if banner is None or banner.until <= self._now():
            return None
        return banner

    def clear_banner(self) -> None:
        """The update was put off (its drain lifted): the banner goes."""
        self._banner = None

    def banner_version(self) -> str:
        """The console event version of the banner: it moves when one is
        shown or goes, so open consoles read it within seconds."""
        banner = self.banner()
        return "" if banner is None else banner.since.isoformat()

    def roster(self, principal: Principal) -> Roster:
        """Active admins' linked Telegram chats, minus anyone who turned
        Telegram off for deploy notices."""
        require(principal, Permission.DEPLOY_AGENT)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT t.chat_id, u.id AS user_id FROM telegram_links t"
                " JOIN users u ON u.id = t.user_id"
                " WHERE u.role = 'admin' AND u.status = 'active' AND u.kind = 'human'"
                " AND NOT EXISTS (SELECT 1 FROM notification_prefs p"
                "   WHERE p.user_id = u.id AND p.category = 'deploy'"
                "   AND p.channel = 'telegram' AND p.strategy_id IS NULL AND p.enabled = 0)"
                " ORDER BY u.id"
            )
        return Roster(
            admins=[RosterEntry(user_id=r["user_id"], chat_id=str(r["chat_id"])) for r in rows],
            updated_at=self._now(),
        )

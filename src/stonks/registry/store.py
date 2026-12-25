"""StrategyRegistry — SQLite metadata + on-disk artifact bundles.

Registers freshly-lab'd strategies in ``shadow`` status by default. A human
(or a soak-time policy) promotes them to ``active``; drift or bad live
performance can flip them back to ``shadow`` or all the way to ``retired``.

Governance (BL-24): :meth:`StrategyRegistry.set_status` is the only writer of
``strategies.status``. Every change writes one append-only ``status_changes``
row (actor, from, to, reason, override flag, go-live report) in the same
transaction. Moving to ``active`` needs a passing go-live report for that
strategy, or ``override=True`` with a reason of at least
``MIN_OVERRIDE_REASON_CHARS`` characters. Demotions (``shadow``, ``retired``)
are always allowed but need a reason.
"""

from __future__ import annotations

import contextlib
import dataclasses
import importlib
import json
import math
import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, get_args

from stonks.core.paths import resolve_stored_path
from stonks.core.protocols import Strategy, SurvivalReport
from stonks.registry.artifact import ArtifactBundle, trusted_bundle
from stonks.registry.ids import check_name, generated_id
from stonks.registry.integrity import bundle_sha256
from stonks.registry.provenance import REFINABLE_SOURCES, code_identity, creator_for
from stonks.store.state import SqliteState

_ALLOWED_STATUSES = ("active", "shadow", "retired")

#: Folder under the artifacts folder with the fitted strategies of passing
#: lab runs nobody registered yet, one folder per run id. The underscore
#: keeps it apart from every strategy id.
FITTED_SUBDIR = "_fitted"

#: Minimum length (after trimming) of the reason for a promotion override.
MIN_OVERRIDE_REASON_CHARS = 20

InterventionKind = Literal["status", "risk_reset", "manual_order", "config", "review"]
_INTERVENTION_KINDS: tuple[str, ...] = get_args(InterventionKind)


class GovernanceError(ValueError):
    """A status change or intervention broke a governance rule (missing
    actor, missing or short reason, ...)."""


class PromotionRefused(GovernanceError):
    """Promotion to ``active`` without a passing go-live report and without
    an override."""


class ArtifactChangedError(GovernanceError):
    """The files of a stored bundle no longer match their recorded hash
    (REQ-STRAT-REG-18). The message is plain words and holds no path."""

    def __init__(self, what: str) -> None:
        super().__init__(
            f"the saved files of {what} changed since they were stored, so it was not loaded. "
            "Restore them from a backup, or register the strategy again."
        )


def verify_bundle(what: str, folder: Path, expected: str | None) -> None:
    """Raise :class:`ArtifactChangedError` when the bundle in ``folder`` is
    not the one whose hash was stored. ``expected`` is ``None`` for a bundle
    stored before hashes were kept: it passes."""
    if expected is not None and bundle_sha256(folder) != expected:
        raise ArtifactChangedError(what)


@dataclass(frozen=True)
class StatusChange:
    """One row of the intervention log."""

    id: int
    strategy_id: str | None
    kind: str
    from_status: str | None
    to_status: str | None
    actor: str
    reason: str
    override: bool
    golive_passed: bool | None
    golive_report: dict[str, Any] | None
    created_at: str


@dataclass
class StrategyHandle:
    id: str
    class_path: str
    params: dict[str, Any]
    artifact_path: Path
    status: str
    created_at: str
    updated_at: str
    #: The hash of the bundle when it was stored, ``None`` on older rows.
    artifact_sha256: str | None = None
    #: Who made it: a user id, or ``lab``, ``studio``, ``starter``,
    #: ``system`` (REQ-STRAT-REG-16). ``None`` when nobody is on record.
    created_by: str | None = None
    #: The code it was registered with (REQ-STRAT-REG-17), ``None`` on
    #: rows registered before it was kept.
    code_identity: dict[str, Any] | None = None


class StrategyRegistry:
    def __init__(
        self,
        state: SqliteState,
        artifacts_dir: Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """``clock`` returns an aware datetime for every timestamp the
        registry writes (default: the system clock). Tests pin it (TT-06)."""
        self._state = state
        self._artifacts_dir = Path(artifacts_dir)
        self._artifacts_dir.mkdir(parents=True, exist_ok=True)
        self._clock = clock

    # ---- writes ------------------------------------------------------------

    def register(
        self,
        strategy: Strategy,
        reports: Sequence[SurvivalReport],
        strategy_id: str | None = None,
        *,
        meta: Mapping[str, Any] | None = None,
        actor: str | None = None,
        reason: str | None = None,
        created_by: str | None = None,
    ) -> str:
        """Write the artifact bundle, then the strategy (``shadow``) and its
        reports in one transaction. ``meta`` joins ``meta.json`` (lab
        provenance). ``created_by`` is who made it (REQ-STRAT-REG-16), by
        default the person behind ``actor``, ``lab`` or ``system``. The code
        identity is recorded with it (REQ-STRAT-REG-17). With a ``reason``
        the registration is also logged in ``status_changes`` (from none to
        ``shadow``, by ``actor``) in the same transaction (REQ-LAB-XAREA-1). All or nothing (REQ-LAB-RUN-16): when
        any step fails, the rows roll back and a bundle folder this call
        created is removed."""
        # The id names a folder: check it before any file is written
        # (REQ-STRAT-SEC-4).
        sid = self._generate_id(strategy) if strategy_id is None else check_name(strategy_id)
        # Check before writing any artifact file: a failed INSERT after the
        # write would otherwise overwrite the existing strategy's artifact.
        if self._state.sql("SELECT 1 FROM strategies WHERE id = ?", [sid]):
            raise ValueError(f"strategy id {sid!r} is already registered")
        class_path = f"{type(strategy).__module__}:{type(strategy).__name__}"
        params = dict(getattr(strategy, "params", {}))
        now = self._now_iso()
        artifact_path = self._artifacts_dir / sid

        # The strategy persists itself first (params + any fitted state such
        # as ``fitted_state.json``); the bundle then adds reports and merges
        # its registry metadata into ``meta.json`` without dropping the
        # strategy's own keys.
        log_actor = _require_actor(actor or "system") if reason is not None else None
        log_reason = _require_reason(reason, what="registration") if reason is not None else None
        creator = (created_by or "").strip() or creator_for(actor)
        identity = code_identity(class_path, meta)
        created = not artifact_path.exists()
        try:
            self._write_bundle(strategy, artifact_path, class_path, params, reports, now, meta)
            self._insert(
                sid,
                class_path,
                params,
                reports,
                now,
                log_actor,
                log_reason,
                artifact_sha256=bundle_sha256(artifact_path),
                created_by=creator,
                code_identity=identity,
            )
        except BaseException:
            if created:
                shutil.rmtree(artifact_path, ignore_errors=True)
            raise
        return sid

    @property
    def fitted_dir(self) -> Path:
        return self._artifacts_dir / FITTED_SUBDIR

    def keep_fitted(
        self,
        run_id: str,
        strategy: Strategy,
        reports: Sequence[SurvivalReport],
        *,
        meta: Mapping[str, Any] | None = None,
    ) -> str:
        """Keep a lab run's fitted strategy without registering it, and
        return the hash of its files. Nothing stays when a step fails."""
        folder = self.fitted_dir / check_name(run_id, what="run id")
        try:
            self._write_bundle(
                strategy,
                folder,
                f"{type(strategy).__module__}:{type(strategy).__name__}",
                dict(getattr(strategy, "params", {})),
                reports,
                self._now_iso(),
                meta,
            )
            sha = bundle_sha256(folder)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        if sha is None:  # pragma: no cover - the folder was just written
            raise FileNotFoundError(folder)
        return sha

    def load_fitted(
        self, run_id: str, class_path: str, sha256: str
    ) -> tuple[Strategy, list[SurvivalReport], dict[str, Any]]:
        """The strategy :meth:`keep_fitted` kept, with its reports and
        provenance. The folder and the hash are checked first, as in
        :meth:`load`."""
        folder = self.fitted_dir / check_name(run_id, what="run id")
        self.trusted_path(FITTED_SUBDIR, folder)
        verify_bundle(f"lab run {run_id!r}", folder, sha256)
        bundle = ArtifactBundle.load(folder)
        strategy = _restore(class_path, bundle.params, lambda: folder)
        return strategy, bundle.reports, bundle.meta

    def _write_bundle(
        self,
        strategy: Strategy,
        artifact_path: Path,
        class_path: str,
        params: dict[str, Any],
        reports: Sequence[SurvivalReport],
        now: str,
        meta: Mapping[str, Any] | None,
    ) -> None:
        save = getattr(strategy, "save", None)
        if callable(save):
            artifact_path.mkdir(parents=True, exist_ok=True)
            save(artifact_path)
        ArtifactBundle(
            path=artifact_path,
            class_path=class_path,
            params=params,
            reports=list(reports),
            created_at=now,
            meta=dict(meta or {}),
        ).save()

    def _insert(
        self,
        sid: str,
        class_path: str,
        params: dict[str, Any],
        reports: Sequence[SurvivalReport],
        now: str,
        actor: str | None,
        reason: str | None,
        *,
        artifact_sha256: str | None,
        created_by: str,
        code_identity: Mapping[str, Any],
    ) -> None:
        with self._state.transaction():
            self._state.execute(
                """
                INSERT INTO strategies
                    (id, class_path, params_json, artifact_path, artifact_sha256, status,
                     created_at, updated_at, created_by, code_identity_json)
                VALUES (?, ?, ?, ?, ?, 'shadow', ?, ?, ?, ?)
                """,
                # Relative to the artifacts folder (TO-09), so a restore
                # into another data folder still finds the bundle.
                [
                    sid,
                    class_path,
                    json.dumps(params, sort_keys=True),
                    sid,
                    artifact_sha256,
                    now,
                    now,
                    created_by,
                    json.dumps(dict(code_identity), sort_keys=True, default=str),
                ],
            )
            for r in reports:
                self._state.execute(
                    """
                    INSERT INTO survival_reports
                        (strategy_id, test_id, passed, metrics_json, notes, created_at,
                         not_needed)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        sid,
                        r.test_id,
                        1 if r.passed else 0,
                        json.dumps(dict(r.metrics), sort_keys=True),
                        r.notes,
                        now,
                        1 if r.not_needed else 0,
                    ],
                )
            if actor is not None and reason is not None:
                self._log(
                    strategy_id=sid,
                    kind="status",
                    from_status=None,
                    to_status="shadow",
                    actor=actor,
                    reason=reason,
                    override=False,
                    golive_passed=None,
                    golive_report=None,
                    created_at=now,
                )

    def set_status(
        self,
        strategy_id: str,
        status: str,
        *,
        actor: str | None = None,
        reason: str | None = None,
        golive_report: Any = None,
        override: bool = False,
    ) -> StatusChange | None:
        """Change a strategy's status and log it; the only status writer.

        ``golive_report`` is duck-typed (``production.golive.GoLiveReport``):
        it needs ``passed`` and ``strategy_id`` and is stored as JSON. Setting
        the current status again changes nothing, logs nothing and returns
        ``None``. Raises ``KeyError`` for an unknown id, ``ValueError`` for an
        unknown status, :class:`PromotionRefused` / :class:`GovernanceError`
        when a rule is broken (nothing is written then).
        """
        if status not in _ALLOWED_STATUSES:
            raise ValueError(f"status must be one of {_ALLOWED_STATUSES}, got {status!r}")
        paused: list[str] = []
        with self._state.transaction():
            current = self._get_handle(strategy_id).status
            if current == status:
                return None
            actor_ = _require_actor(actor)
            reason_, golive_passed = _check_transition(
                strategy_id, current, status, reason, golive_report, override
            )
            now = self._now_iso()
            # Log first: the ``strategies_status_audited`` trigger only lets
            # the UPDATE through when the latest log row matches it.
            change = self._log(
                strategy_id=strategy_id,
                kind="status",
                from_status=current,
                to_status=status,
                actor=actor_,
                reason=reason_,
                override=override,
                golive_passed=golive_passed,
                golive_report=_report_json(golive_report),
                created_at=now,
            )
            cur = self._state.execute(
                "UPDATE strategies SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
                [status, now, strategy_id, current],
            )
            if cur.rowcount != 1:  # pragma: no cover - guarded by the transaction
                raise GovernanceError(f"strategy {strategy_id!r} changed status concurrently")
            if current == "active":
                # BE-01: auto trades only an active strategy. Its running auto
                # subscriptions pause in this same transaction. Imported here:
                # the registry sits below production.
                from stonks.production.auto_pause import pause_auto_for_strategy

                paused = pause_auto_for_strategy(self._state, strategy_id, status, notify=False)
        # REQ-STRAT-XA-3, REQ-ACCT-SUB-14: every follower hears of it once,
        # with the pause of their live follows in the same notice.
        from stonks.production.status_notices import tell_followers

        tell_followers(
            self._state,
            change_id=change.id,
            strategy_id=strategy_id,
            from_status=current,
            to_status=status,
            reason=change.reason,
            paused=paused,
        )
        return change

    def record_intervention(
        self,
        kind: InterventionKind,
        *,
        actor: str,
        reason: str,
        strategy_id: str | None = None,
    ) -> StatusChange:
        """Log a non-status intervention (risk reset, manual order, config
        change, periodic review). Status changes go through
        :meth:`set_status` only."""
        return log_intervention(
            self._state,
            kind,
            actor=actor,
            reason=reason,
            strategy_id=strategy_id,
            created_at=self._now_iso(),
        )

    def set_creator(self, strategy_id: str, user_id: str) -> bool:
        """Name the person behind a strategy a source registered (the owner
        of the lab job or the Studio draft, REQ-STRAT-REG-16). A strategy a
        person or the starter set made keeps its creator. Whether it
        changed."""
        person = (user_id or "").strip()
        if not person:
            return False
        marks = ", ".join("?" for _ in REFINABLE_SOURCES)
        cur = self._state.execute(
            "UPDATE strategies SET created_by = ? WHERE id = ?"
            f" AND (created_by IS NULL OR created_by IN ({marks}))",
            [person, strategy_id, *REFINABLE_SOURCES],
        )
        return cur.rowcount == 1

    def record_missing_hashes(self) -> list[str]:
        """Record the hash of every bundle stored before hashes were kept,
        as its files are now (REQ-STRAT-REG-18). Each is written once and
        never replaced. The strategy ids written for."""
        done: set[str] = set()
        for table, key in (("strategies", "id"), ("model_versions", "strategy_id")):
            rows = self._state.sql(
                f"SELECT rowid AS n, {key} AS sid, artifact_path FROM {table}"
                " WHERE artifact_sha256 IS NULL AND artifact_path IS NOT NULL"
            )
            for row in rows:
                sha = bundle_sha256(self.resolve_artifact_path(row["artifact_path"]))
                if sha is None:
                    continue
                cur = self._state.execute(
                    f"UPDATE {table} SET artifact_sha256 = ?"
                    " WHERE rowid = ? AND artifact_path = ? AND artifact_sha256 IS NULL",
                    [sha, row["n"], row["artifact_path"]],
                )
                if cur.rowcount:
                    done.add(str(row["sid"]))
        return sorted(done)

    # ---- reads -------------------------------------------------------------

    def load(self, strategy_id: str) -> Strategy:
        """The strategy with its stored params and fitted state. Raises
        :class:`ArtifactChangedError` before any of it is read when the
        bundle is not the one that was stored."""
        handle = self._get_handle(strategy_id)
        self.verify_files(
            strategy_id,
            f"strategy {strategy_id!r}",
            handle.artifact_path,
            handle.artifact_sha256,
        )
        return _restore(
            handle.class_path,
            handle.params,
            lambda: self.trusted_path(strategy_id, handle.artifact_path),
        )

    def list_active(self) -> list[StrategyHandle]:
        return self._query("SELECT * FROM strategies WHERE status='active' ORDER BY created_at")

    def list_all(
        self, status: str | None = None, *, created_by: str | None = None
    ) -> list[StrategyHandle]:
        """Every strategy, oldest first, of one ``status`` and one creator
        (``created_by``: a user id or a source) when given."""
        where: list[str] = []
        params: list[Any] = []
        if status is not None:
            if status not in _ALLOWED_STATUSES:
                raise ValueError(f"status must be one of {_ALLOWED_STATUSES}, got {status!r}")
            where.append("status = ?")
            params.append(status)
        if created_by is not None:
            where.append("created_by = ?")
            params.append(created_by)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        return self._query(f"SELECT * FROM strategies{clause} ORDER BY created_at", params)

    def get_reports(self, strategy_id: str) -> list[SurvivalReport]:
        rows = self._state.sql(
            "SELECT * FROM survival_reports WHERE strategy_id=? ORDER BY created_at",
            [strategy_id],
        )
        return [
            SurvivalReport(
                test_id=row["test_id"],
                passed=bool(row["passed"]),
                metrics=json.loads(row["metrics_json"]),
                notes=row["notes"] or "",
                # a state DB from before migration 122 has no such column
                not_needed="not_needed" in row.keys() and bool(row["not_needed"]),  # noqa: SIM118
            )
            for row in rows
        ]

    def status_history(self, strategy_id: str) -> list[StatusChange]:
        """The strategy's logged changes and interventions, oldest first."""
        rows = self._state.sql(
            "SELECT * FROM status_changes WHERE strategy_id = ? ORDER BY id", [strategy_id]
        )
        return [_change_from_row(r) for r in rows]

    # ---- internals ---------------------------------------------------------

    def _log(self, **fields: Any) -> StatusChange:
        return _insert_change(self._state, **fields)

    def _get_handle(self, strategy_id: str) -> StrategyHandle:
        rows = self._query("SELECT * FROM strategies WHERE id=?", [strategy_id])
        if not rows:
            raise KeyError(strategy_id)
        return rows[0]

    def _query(self, query: str, params: list | None = None) -> list[StrategyHandle]:
        return [
            StrategyHandle(
                id=row["id"],
                class_path=row["class_path"],
                params=json.loads(row["params_json"]),
                artifact_path=self.resolve_artifact_path(row["artifact_path"]),
                status=row["status"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                # a state DB read before its migration has no such column
                artifact_sha256=dict(row).get("artifact_sha256"),
                created_by=dict(row).get("created_by"),
                code_identity=_json_or_none(dict(row).get("code_identity_json")),
            )
            for row in self._state.sql(query, params or [])
        ]

    def resolve_artifact_path(self, stored: str) -> Path:
        """The bundle folder for a stored ``artifact_path`` (TO-09).

        New rows hold a path relative to the artifacts folder. Rows written
        before that hold an absolute path under the data folder of the
        time; those resolve to the same bundle name under the current
        artifacts folder (a restore into a new data folder). A path
        outside the artifacts folder is never used (REQ-STRAT-SEC-9).

        Either spelling may come from Windows (backslashes, a drive letter) and be
        read on Linux, or the other way round, after the data folder moves
        into a container (:func:`stonks.core.paths.resolve_stored_path`).
        """
        return resolve_stored_path(str(stored), self._artifacts_dir)

    def trusted_path(self, strategy_id: str, path: Path) -> Path:
        """``path`` once it is known to be the strategy's own folder
        (:func:`~stonks.registry.artifact.trusted_bundle`). Every loader
        of fitted state calls this first."""
        return trusted_bundle(self._artifacts_dir, strategy_id, path)

    def verify_files(self, strategy_id: str, what: str, path: Path, sha256: str | None) -> None:
        """Check where the bundle is, then what it holds. The folder comes
        first: the hash reads every file, and must not follow a link out of
        the artifacts folder. A path outside is refused even when nothing is
        there. A missing folder in the right place is left to the hash."""
        with contextlib.suppress(FileNotFoundError):
            self.trusted_path(strategy_id, path)
        verify_bundle(what, path, sha256)

    def _now_iso(self) -> str:
        if self._clock is None:
            return _iso_now()
        return self._clock().astimezone(UTC).isoformat(timespec="seconds")

    def _generate_id(self, strategy: Strategy) -> str:
        return generated_id(getattr(strategy, "id", None), uuid.uuid4().hex[:8])


def log_intervention(
    state: SqliteState,
    kind: InterventionKind,
    *,
    actor: str,
    reason: str,
    strategy_id: str | None = None,
    created_at: str | None = None,
) -> StatusChange:
    """Log a non-status intervention in ``status_changes``. The writer of
    :meth:`StrategyRegistry.record_intervention`, and of places that hold
    only the state store (a console setting, REQ-STRAT-CODE-8). A
    ``review`` names its strategy."""
    if kind == "status" or kind not in _INTERVENTION_KINDS:
        allowed = [k for k in _INTERVENTION_KINDS if k != "status"]
        raise GovernanceError(f"intervention kind must be one of {allowed}, got {kind!r}")
    if kind == "review" and not strategy_id:
        raise GovernanceError("a review names the strategy it reviewed")
    with state.transaction():
        return _insert_change(
            state,
            strategy_id=strategy_id,
            kind=kind,
            from_status=None,
            to_status=None,
            actor=_require_actor(actor),
            reason=_require_reason(reason, what=kind),
            override=False,
            golive_passed=None,
            golive_report=None,
            created_at=created_at or _iso_now(),
        )


def _insert_change(state: SqliteState, **fields: Any) -> StatusChange:
    golive_passed = fields["golive_passed"]
    cur = state.execute(
        """
        INSERT INTO status_changes
            (strategy_id, kind, from_status, to_status, actor, reason, override,
             golive_passed, golive_report_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            fields["strategy_id"],
            fields["kind"],
            fields["from_status"],
            fields["to_status"],
            fields["actor"],
            fields["reason"],
            1 if fields["override"] else 0,
            None if golive_passed is None else int(golive_passed),
            fields["golive_report"],
            fields["created_at"],
        ],
    )
    (row,) = state.sql("SELECT * FROM status_changes WHERE id = ?", [cur.lastrowid])
    return _change_from_row(row)


def _restore(class_path: str, params: dict[str, Any], folder: Callable[[], Path]) -> Strategy:
    """The strategy of a checked bundle. Prefers the class's own loader, so
    the fitted state saved with it is restored; a bare constructor only gets
    the params (and ``folder`` is never asked for)."""
    module_name, cls_name = class_path.split(":", 1)
    cls = getattr(importlib.import_module(module_name), cls_name)
    loader = getattr(cls, "load", None)
    return loader(folder()) if callable(loader) else cls(params)


def _require_actor(actor: str | None) -> str:
    if not isinstance(actor, str) or not actor.strip():
        raise GovernanceError("an actor is required for every status change")
    return actor.strip()


def _require_reason(reason: str | None, *, what: str) -> str:
    if not isinstance(reason, str) or not reason.strip():
        raise GovernanceError(f"a reason is required for {what}")
    return reason.strip()


def _check_transition(
    strategy_id: str,
    current: str,
    status: str,
    reason: str | None,
    golive_report: Any,
    override: bool,
) -> tuple[str, bool | None]:
    """Apply the promotion rules; returns the reason to log and whether the
    go-live report passed (``None`` without one). A report only counts when
    it was evaluated for this strategy (it must name it) in its current
    status. A mapping report is read by its keys."""
    golive_passed = None if golive_report is None else bool(_report_field(golive_report, "passed"))
    if status != "active":
        return _require_reason(reason, what=f"moving a strategy to {status!r}"), golive_passed
    if golive_report is not None:
        report_sid = _report_field(golive_report, "strategy_id")
        report_status = _report_field(golive_report, "status", current)
        problem = None
        if report_sid is None:
            problem = f"go-live report names no strategy, so it cannot count for {strategy_id!r}"
        elif report_sid != strategy_id:
            problem = (
                f"go-live report is for another strategy ({report_sid!r}), not {strategy_id!r}"
            )
        elif report_status != current:
            problem = (
                f"go-live report is stale: evaluated while {report_status!r}, "
                f"strategy is now {current!r}"
            )
        if problem is not None:
            golive_passed = False
            if not override:
                raise PromotionRefused(problem)
    if override:
        text = (reason or "").strip()
        if len(text) < MIN_OVERRIDE_REASON_CHARS:
            raise GovernanceError(
                f"a promotion override needs a reason of at least "
                f"{MIN_OVERRIDE_REASON_CHARS} characters"
            )
        return text, golive_passed
    if golive_report is None:
        raise PromotionRefused(
            f"promoting {strategy_id!r} needs a passing go-live check "
            "(or an override with a reason)"
        )
    if not golive_passed:
        failed = [
            f"{_report_field(c, 'name', '?')}: {_report_field(c, 'detail', '')}".rstrip(": ")
            for c in _report_field(golive_report, "checks", None) or []
            if not _report_field(c, "passed", False)
        ]
        raise PromotionRefused(
            f"go-live check failed for {strategy_id!r}: " + ("; ".join(failed) or "no checks")
        )
    text = (reason or "").strip()
    return text or "go-live check passed", golive_passed


def _report_field(report: Any, name: str, default: Any = None) -> Any:
    """A go-live report's field: a mapping's key, else an attribute."""
    if isinstance(report, Mapping):
        return report.get(name, default)
    return getattr(report, name, default)


def _report_json(report: Any) -> str | None:
    if report is None:
        return None
    if dataclasses.is_dataclass(report) and not isinstance(report, type):
        payload: Any = dataclasses.asdict(report)
        payload["passed"] = bool(report.passed)
    elif isinstance(report, Mapping):
        payload = dict(report)
    else:
        to_dict = getattr(report, "to_dict", None) or getattr(report, "model_dump", None)
        payload = to_dict() if callable(to_dict) else {"passed": bool(report.passed)}
    return json.dumps(_finite(payload), sort_keys=True, default=str, allow_nan=False)


def _finite(value: Any) -> Any:
    """Strict JSON: non-finite floats become ``None``."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_finite(v) for v in value]
    return value


def _change_from_row(row: Any) -> StatusChange:
    passed = row["golive_passed"]
    report = row["golive_report_json"]
    return StatusChange(
        id=row["id"],
        strategy_id=row["strategy_id"],
        kind=row["kind"],
        from_status=row["from_status"],
        to_status=row["to_status"],
        actor=row["actor"],
        reason=row["reason"],
        override=bool(row["override"]),
        golive_passed=None if passed is None else bool(passed),
        golive_report=json.loads(report) if report else None,
        created_at=row["created_at"],
    )


def _json_or_none(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _iso_now() -> str:
    """The system clock; golden tests patch this module function."""
    return datetime.now(UTC).isoformat(timespec="seconds")

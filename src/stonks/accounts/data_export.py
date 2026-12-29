"""``DataExportService``: a person downloads their own data (GDPR article 15
and 20, REQ-ACCT-SIGNUP-24).

Started from a session with a fresh second factor, at most once in 24
hours (REQ-ACCT-REG-10), run as the ``account_export`` job. The job asks
every account data hook (:mod:`stonks.accounts.hooks`, REQ-QUAL-XA-3) for
its rows and writes one zip under ``<data dir>/exports/<user_id>/``: a JSON
and a CSV file per table (secrets left out: password and token hashes,
sealed second-factor and broker secrets, push keys), the person's own
universe definitions from the lake, and a ``README.txt``. The link works
for 24 hours, then the ``account_cleanup`` job deletes the file. A notice
goes to the person's in-app feed when it is ready.

The archive covers all of a person's books data (REQ-BOOKS-SEC-5): trades
and other broker activities, journal reviews with their history and
pictures, cash flows, imports and saved mappings, and tax settings and lot
picks. A stored picture is a file of its own in the zip.

An admin exports one person's data with ``stonks users export``
(REQ-ACCT-ID-11): the same :meth:`DataExportService.build`, so the same
file.
"""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
import zipfile
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.accounts.hooks.base import (
    ExportContext,
    LakeFactory,
    Rows,
    account_hooks,
    claimed_tables,
)
from stonks.app.errors import ConflictError, NotFoundError, RateLimitedError
from stonks.core.cancel import checkpoint
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.store.state import SqliteState

_log = get_logger("stonks.accounts.data_export")

StateFactory = Callable[[], AbstractContextManager[SqliteState]]
Clock = Callable[[], datetime]
#: Puts an event in the person's feed (the notification router in the app).
Publish = Callable[[SqliteState, Event], Any]

EXPORT_JOB = "account_export"
#: How long the link works, and how long until the next export may start.
KEEP_HOURS = 24
#: Export states that count toward the one-a-day limit (a failed one does not).
_COUNTED = ("queued", "ready", "expired")

#: Columns never exported (secrets and their hashes).
_SECRET = re.compile(
    r"(hash|_enc$|secret|password|token$|^token|p256dh|^auth$|endpoint|keys_json|credential|body_sealed)",
    re.IGNORECASE,
)
#: Tables never exported: only hashes or link tokens in them, or an email
#: anyone can type at the sign-in page.
_SKIP = frozenset(
    {
        "sessions",
        "recovery_codes",
        "account_tokens",
        "account_emails",
        "login_attempts",
        "login_refusals",
    }
)


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def _csv(rows: Rows) -> str:
    """One table as CSV: a header of every column seen."""
    columns: list[str] = []
    for row in rows:
        columns += [k for k in row if k not in columns]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


@dataclass(frozen=True)
class ExportInfo:
    id: str
    status: str
    created_at: str
    expires_at: str
    downloaded_at: str | None
    job_id: str | None
    error: str | None

    @classmethod
    def from_row(cls, row: Any) -> ExportInfo:
        return cls(
            id=row["id"],
            status=row["status"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            downloaded_at=row["downloaded_at"],
            job_id=row["job_id"],
            error=row["error"],
        )


README = """Your Stonks data
================

Exported {when} for account {user_id}.

Each table that holds your rows is here twice: as a .json file (a list of
objects) and as a .csv file in the csv folder (one row a line, for a
spreadsheet). Secrets are left out: password and link hashes, the second
factor's secret, broker credentials and push device keys.

- users: your profile (email, name, role, time zone, dates).
- consents: the terms and notices you accepted, with versions.
- portfolios, orders, fills and the other portfolio files: your
  portfolios and their orders, fills, snapshots and journal.
- universe_access and universe_definitions: the universes you made.
- Your books: trades and other activities from brokers and CSV imports
  (broker_activities), journal reviews and their history
  (trade_annotations, trade_review_versions, trade_labels) with their
  pictures as image files (journal_review_images), cash flows
  (portfolio_cash_flows), imports and saved mappings (statement_imports,
  statement_import_holdings, statement_mappings), and tax settings and
  lot picks (portfolio_tax_settings, tax_lot_picks).
- audit_log: the security log of your own actions.

The link to this file works for 24 hours after it was made.
"""


class DataExportService:
    def __init__(
        self,
        state_factory: StateFactory,
        *,
        data_dir: Callable[[], Path],
        clock: Clock | None = None,
        lake: LakeFactory | None = None,
        publish: Publish | None = None,
    ) -> None:
        self._state_factory = state_factory
        self._data_dir = data_dir
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lake = lake
        self._publish = publish

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._state_factory() as state:
            yield state

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    # ---- requests --------------------------------------------------------------

    def create(self, user_id: str, *, actor: str, ip: str | None = None) -> ExportInfo:
        """A queued export row (the caller submits the job and checks the
        step-up). At most one in 24 hours: a second raises
        :class:`RateLimitedError` with the time left (a failed one does not
        count)."""
        export_id = f"exp_{uuid.uuid4().hex[:12]}"
        now = self._now()
        with self._state() as state, state.transaction():
            self._check_daily(state, user_id, now)
            state.execute(
                "INSERT INTO account_exports (id, user_id, status, created_at, expires_at)"
                " VALUES (?, ?, 'queued', ?, ?)",
                [export_id, user_id, _iso(now), _iso(now + timedelta(hours=KEEP_HOURS))],
            )
            AuditLog(state).record(
                actor,
                "account.export.requested",
                "user",
                user_id,
                details={"export_id": export_id},
                ip=ip,
            )
        return self.get(user_id, export_id)

    @staticmethod
    def _check_daily(state: SqliteState, user_id: str, now: datetime) -> None:
        since = _iso(now - timedelta(hours=KEEP_HOURS))
        marks = ", ".join("?" for _ in _COUNTED)
        rows = state.sql(
            "SELECT MAX(created_at) AS last FROM account_exports WHERE user_id = ?"
            f" AND created_at > ? AND status IN ({marks})",
            [user_id, since, *_COUNTED],
        )
        last = rows[0]["last"] if rows else None
        if last is None:
            return
        wait = datetime.fromisoformat(last) + timedelta(hours=KEEP_HOURS) - now
        seconds = max(1, int(wait.total_seconds()))
        raise RateLimitedError(
            "you can download your data once a day; the last export is still offered",
            retry_after=seconds,
        )

    def attach_job(self, export_id: str, job_id: str) -> None:
        with self._state() as state:
            state.execute("UPDATE account_exports SET job_id = ? WHERE id = ?", [job_id, export_id])

    def list(self, user_id: str) -> list[ExportInfo]:
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM account_exports WHERE user_id = ? ORDER BY created_at DESC, id",
                [user_id],
            )
        return [ExportInfo.from_row(r) for r in rows]

    def get(self, user_id: str, export_id: str) -> ExportInfo:
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM account_exports WHERE id = ? AND user_id = ?", [export_id, user_id]
            )
        if not rows:
            raise NotFoundError(f"export {export_id!r} not found")
        return ExportInfo.from_row(rows[0])

    def download(self, user_id: str, export_id: str, *, ip: str | None = None) -> Path:
        """The file of a ready, unexpired export of ``user_id``."""
        with self._state() as state, state.transaction():
            rows = state.sql(
                "SELECT * FROM account_exports WHERE id = ? AND user_id = ?", [export_id, user_id]
            )
            if not rows:
                raise NotFoundError(f"export {export_id!r} not found")
            row = rows[0]
            if row["status"] != "ready" or self._now() >= datetime.fromisoformat(row["expires_at"]):
                raise ConflictError("this export is not ready or has expired; request a new one")
            path = self._data_dir() / row["path"]
            if not path.is_file():
                raise ConflictError("this export is not ready or has expired; request a new one")
            state.execute(
                "UPDATE account_exports SET downloaded_at = ? WHERE id = ?",
                [_iso(self._now()), export_id],
            )
            AuditLog(state).record(
                f"user:{user_id}",
                "account.export.downloaded",
                "user",
                user_id,
                details={"export_id": export_id},
                ip=ip,
            )
        return path

    # ---- the job -------------------------------------------------------------------

    def run(self, export_id: str) -> dict[str, Any]:
        """Write the zip (the ``account_export`` job)."""
        with self._state() as state:
            rows = state.sql("SELECT * FROM account_exports WHERE id = ?", [export_id])
            if not rows:
                raise NotFoundError(f"export {export_id!r} not found")
            user_id = rows[0]["user_id"]
            try:
                payload = self.collect(state, user_id)
                rel = Path("exports") / user_id / f"{export_id}.zip"
                target = self._data_dir() / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self.pack(user_id, payload))
            except BaseException as exc:  # the time limit stops it with a signal
                state.execute(
                    "UPDATE account_exports SET status = 'failed', error = ? WHERE id = ?",
                    ["the export could not be written; try again", export_id],
                )
                if not isinstance(exc, Exception):
                    raise
                raise ConflictError("the export could not be written; try again") from exc
            with state.transaction():
                state.execute(
                    "UPDATE account_exports SET status = 'ready', path = ? WHERE id = ?",
                    [rel.as_posix(), export_id],
                )
                AuditLog(state).record(
                    "service:system",
                    "account.export.ready",
                    "user",
                    user_id,
                    details={"export_id": export_id},
                )
            self._notify(state, user_id)
        return {"export_id": export_id, "tables": len(payload)}

    def _notify(self, state: SqliteState, user_id: str) -> None:
        """A notice in the person's feed (REQ-ACCT-REG-10). A failure is
        logged: the export itself is ready either way."""
        if self._publish is None:
            return
        event = Event(
            category="system",
            title="Your data export is ready",
            body="Download it from your profile. The link works for 24 hours.",
            audience=Audience.users(user_id),
            deep_link="/profile",
        )
        try:
            self._publish(state, event)
        except Exception as exc:
            _log.warning("account.export.notice_failed", error_type=type(exc).__name__)

    def build(self, user_id: str) -> bytes:
        """The zip of ``user_id``'s data, as the job writes it."""
        with self._state() as state:
            return self.pack(user_id, self.collect(state, user_id))

    def export_for_admin(self, user_id: str, *, actor: str) -> bytes:
        """An admin's export of one person's data (REQ-ACCT-ID-11): the
        same zip as the person's own, with an audit row naming the admin."""
        with self._state() as state:
            if not state.sql("SELECT 1 FROM users WHERE id = ? AND kind = 'human'", [user_id]):
                raise NotFoundError("no such account")
            AuditLog(state).record(actor, "account.export.admin", "user", user_id)
        return self.build(user_id)

    def collect(self, state: SqliteState, user_id: str) -> dict[str, Rows]:
        """Every hook's rows for ``user_id`` (secret columns left out). A
        table with a user column that no hook names is still swept, so a
        new table is never left out of an export."""
        hooks = account_hooks()
        claimed = claimed_tables(hooks)
        ctx = ExportContext(state, user_id, lake=self._lake, claimed=claimed)
        out: dict[str, Rows] = {}

        def keep(table: str, rows: Rows) -> None:
            if table in _SKIP:
                return
            clean = [{k: v for k, v in r.items() if not _SECRET.search(k)} for r in rows]
            if clean:
                out[table] = clean

        for hook in hooks:
            checkpoint()
            for table, rows in hook.export(ctx).items():
                keep(table, rows)
        for table in self._unclaimed(state, claimed):
            cols = ctx.columns(table)
            owner = next(c for c in ("user_id", "owner_id") if c in cols)
            _log.warning("account.export.unclaimed_table", table=table)
            keep(table, ctx.rows(table, f"{owner} = ?", [user_id]))
        return out

    @staticmethod
    def _unclaimed(state: SqliteState, claimed: frozenset[str]) -> list[str]:
        """Tables with a person column that no hook answers for."""
        out = []
        for r in state.sql(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            " ORDER BY name"
        ):
            name = r["name"]
            if name in claimed or name in _SKIP:
                continue
            cols = {c["name"] for c in state.sql(f"PRAGMA table_info('{name}')")}
            if {"user_id", "owner_id"} & cols:
                out.append(name)
        return out

    def pack(self, user_id: str, payload: dict[str, Rows]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("README.txt", README.format(when=_iso(self._now()), user_id=user_id))
            for table, rows in sorted(payload.items()):
                plain = [self._files_out(zf, table, n, row) for n, row in enumerate(rows, 1)]
                zf.writestr(f"{table}.json", json.dumps(plain, indent=2, default=str))
                zf.writestr(f"csv/{table}.csv", _csv(plain))
        return buf.getvalue()

    @staticmethod
    def _files_out(zf: zipfile.ZipFile, table: str, n: int, row: dict[str, Any]) -> dict[str, Any]:
        """The row with each stored file (a journal picture) written to the
        zip as that file, and its path in the row."""
        out = dict(row)
        for column, value in row.items():
            if isinstance(value, bytes):
                kind = str(row.get("content_type") or "").partition("/")[2]
                name = f"{table}/{row.get('id') or n}.{kind or 'bin'}"
                zf.writestr(name, value)
                out[column] = name
        return out

    # ---- cleanup -------------------------------------------------------------------

    def expire(self) -> dict[str, int]:
        """Delete files of exports past their 24 hours (``account_cleanup``).
        One that fails (its file is in use) stays for the next run."""
        now = _iso(self._now())
        failed = 0
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM account_exports WHERE status IN ('ready', 'queued', 'failed')"
                " AND expires_at <= ?",
                [now],
            )
            for row in rows:
                try:
                    self._expire_one(state, row)
                except Exception as exc:  # one export never stops the others
                    failed += 1
                    _log.error(
                        "account.export.expire_failed",
                        export_id=row["id"],
                        error_type=type(exc).__name__,
                    )
        return {"expired": len(rows) - failed, "failed": failed}

    def _expire_one(self, state: SqliteState, row: Any) -> None:
        if row["path"]:
            (self._data_dir() / row["path"]).unlink(missing_ok=True)
        with state.transaction():
            state.execute(
                "UPDATE account_exports SET status = 'expired', path = NULL WHERE id = ?",
                [row["id"]],
            )
            AuditLog(state).record(
                "service:scheduler",
                "account.export.expired",
                "user",
                row["user_id"],
                details={"export_id": row["id"]},
            )

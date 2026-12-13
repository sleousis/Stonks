"""``DataExportService``: a person downloads their own data (GDPR article 15
and 20, REQ-ACCT-SIGNUP-24).

Started from a session with a fresh second factor, at most
``data_exports_per_day`` a day, run as the ``account_export`` job. The job
writes one zip under ``<data dir>/exports/<user_id>/``: a JSON file per
table of the person's own rows (secrets left out: password and token
hashes, sealed second-factor and broker secrets, push keys), the rows of
their portfolios, the lines of their statement imports, their own audit
rows, and a ``README.txt``. That covers all their books data in one
archive (REQ-BOOKS-SEC-5): trades and other broker activities, journal
reviews with their history, cash flows, imports and saved mappings, and
tax settings and lot picks. The file is
offered for 7 days, then the ``account_cleanup`` job deletes it.
"""

from __future__ import annotations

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
from stonks.app.errors import ConflictError, NotFoundError
from stonks.store.state import SqliteState

StateFactory = Callable[[], AbstractContextManager[SqliteState]]
Clock = Callable[[], datetime]

EXPORT_JOB = "account_export"
KEEP_DAYS = 7

#: Columns never exported (secrets and their hashes).
_SECRET = re.compile(
    r"(hash|_enc$|secret|password|token$|^token|p256dh|^auth$|endpoint|keys_json|credential|body_sealed)",
    re.IGNORECASE,
)
#: Tables never exported (only hashes or link tokens in them).
_SKIP = frozenset(
    {"sessions", "recovery_codes", "account_tokens", "account_emails", "login_attempts"}
)


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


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

Each .json file holds the rows of one table that belong to you, as a list
of objects. Secrets are left out: password and link hashes, the second
factor's secret, broker credentials and push device keys.

- users.json: your profile (email, name, role, time zone, dates).
- consents.json: the terms and notices you accepted, with versions.
- portfolios.json and the portfolio_* files: your portfolios and their
  orders, fills, snapshots and journal.
- Your books: trades and other activities from brokers and CSV imports
  (broker_activities.json), journal reviews and their history
  (trade_annotations.json, trade_review_versions.json, trade_labels.json)
  with its pictures (journal_review_images),
  cash flows (portfolio_cash_flows.json), imports and saved mappings
  (statement_imports.json, statement_import_holdings.json,
  statement_mappings.json), and tax settings and lot picks
  (portfolio_tax_settings.json, tax_lot_picks.json).
- audit_log.json: the security log of your own actions.

This file is offered for 7 days after it was made.
"""


class DataExportService:
    def __init__(
        self,
        state_factory: StateFactory,
        *,
        data_dir: Callable[[], Path],
        clock: Clock | None = None,
    ) -> None:
        self._state_factory = state_factory
        self._data_dir = data_dir
        self._clock = clock or (lambda: datetime.now(UTC))

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._state_factory() as state:
            yield state

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    # ---- requests --------------------------------------------------------------

    def create(self, user_id: str, *, actor: str, ip: str | None = None) -> ExportInfo:
        """A queued export row (the caller submits the job and checks the
        quota and the step-up)."""
        export_id = f"exp_{uuid.uuid4().hex[:12]}"
        now = self._now()
        with self._state() as state, state.transaction():
            state.execute(
                "INSERT INTO account_exports (id, user_id, status, created_at, expires_at)"
                " VALUES (?, ?, 'queued', ?, ?)",
                [export_id, user_id, _iso(now), _iso(now + timedelta(days=KEEP_DAYS))],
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
                payload = self._collect(state, user_id)
                rel = Path("exports") / user_id / f"{export_id}.zip"
                target = self._data_dir() / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self._zip(user_id, payload))
            except Exception as exc:
                state.execute(
                    "UPDATE account_exports SET status = 'failed', error = ? WHERE id = ?",
                    ["the export could not be written; try again", export_id],
                )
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
        return {"export_id": export_id, "tables": len(payload)}

    def _collect(self, state: SqliteState, user_id: str) -> dict[str, list[dict[str, Any]]]:
        tables = [
            r["name"]
            for r in state.sql(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                " ORDER BY name"
            )
        ]
        columns = {t: [c["name"] for c in state.sql(f"PRAGMA table_info('{t}')")] for t in tables}
        portfolios = [
            r["id"] for r in state.sql("SELECT id FROM portfolios WHERE owner_id = ?", [user_id])
        ]
        imports = [
            r["id"]
            for r in state.sql("SELECT id FROM statement_imports WHERE user_id = ?", [user_id])
        ]
        connections = [
            r["id"]
            for r in state.sql("SELECT id FROM broker_connections WHERE user_id = ?", [user_id])
        ]
        out: dict[str, list[dict[str, Any]]] = {}

        def keep(table: str, rows: list[Any]) -> None:
            clean = [{k: r[k] for k in r.keys() if not _SECRET.search(k)} for r in rows]  # noqa: SIM118 (sqlite3.Row iterates values)
            if clean:
                out[table] = clean

        keep("users", state.sql("SELECT * FROM users WHERE id = ?", [user_id]))
        keep(
            "audit_log",
            state.sql(
                "SELECT * FROM audit_log WHERE actor = ? OR (target_kind = 'user' AND"
                " target_id = ?) ORDER BY id",
                [f"user:{user_id}", user_id],
            ),
        )
        for table in tables:
            if table in _SKIP or table in ("users", "audit_log"):
                continue
            cols = columns[table]
            owner = next((c for c in ("user_id", "owner_id") if c in cols), None)
            if owner is not None:
                keep(table, state.sql(f"SELECT * FROM {table} WHERE {owner} = ?", [user_id]))
                continue
            # A row is theirs through their portfolio, their statement import
            # or their broker connection (an account in no portfolio yet).
            parts = [
                (c, ids)
                for c, ids in (
                    ("portfolio_id", portfolios),
                    ("import_id", imports),
                    ("connection_id", connections),
                )
                if c in cols and ids
            ]
            if parts:
                where = " OR ".join(f"{c} IN ({', '.join('?' for _ in ids)})" for c, ids in parts)
                params = [i for _, ids in parts for i in ids]
                keep(table, state.sql(f"SELECT * FROM {table} WHERE {where}", params))
        return out

    def _zip(self, user_id: str, payload: dict[str, list[dict[str, Any]]]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("README.txt", README.format(when=_iso(self._now()), user_id=user_id))
            for table, rows in sorted(payload.items()):
                plain = [self._files_out(zf, table, n, row) for n, row in enumerate(rows, 1)]
                zf.writestr(f"{table}.json", json.dumps(plain, indent=2, default=str))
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

    def expire(self) -> int:
        """Delete files of exports past their 7 days (``account_cleanup``)."""
        now = _iso(self._now())
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM account_exports WHERE status IN ('ready', 'queued', 'failed')"
                " AND expires_at <= ?",
                [now],
            )
            for row in rows:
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
        return len(rows)

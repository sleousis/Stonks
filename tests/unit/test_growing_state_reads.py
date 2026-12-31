"""What the app reads all day stays quick as the state file ages.

The tables named here grow for the life of an install. A read that looks
through one of them, or sorts it, takes milliseconds in every other test and
seconds after a year or two. So this file runs the real readers on an empty
migrated state and asks SQLite how it would answer each statement."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from stonks.accounts.default_book import _system_ended
from stonks.accounts.scope import Scope
from stonks.app.context import AppContext
from stonks.app.data_holds import _dropped_buys
from stonks.app.halts import _sources
from stonks.app.schedule import outside_trading_runs
from stonks.app.strategy_figures import FigureReader
from stonks.app.ticks import TickService
from stonks.auth.service import AuthService
from stonks.config import Settings
from stonks.notify.retention import prune_notifications
from stonks.notify.settings import OutboxSettings
from stonks.ops.backup_health import _last_failure
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)

#: Rows of these go every day, so every row that points to one needs an
#: index: SQLite looks for it on each delete.
PRUNED_EVERY_DAY = {"alerts", "notification_outbox", "assistant_conversations"}


@pytest.fixture
def db(tmp_path) -> Path:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


def plans(db: Path, monkeypatch, tables: set[str], act: Callable[[SqliteState], Any]) -> list[str]:
    """The query plan of each statement of ``act`` that names one of
    ``tables``, with the statement above it."""
    asked: list[tuple[str, list[Any]]] = []
    names = re.compile(rf"\b(FROM|JOIN)\s+({'|'.join(sorted(tables))})\b", re.IGNORECASE)

    def recorder(real):
        def recording(self, query, params=None):
            if names.search(query):
                asked.append((query, list(params or [])))
            return real(self, query, params)

        return recording

    with monkeypatch.context() as patch:
        for method in ("sql", "execute"):
            patch.setattr(SqliteState, method, recorder(getattr(SqliteState, method)))
        with SqliteState(db) as state:
            act(state)
    assert asked, f"nothing read {sorted(tables)}"
    with SqliteState(db) as state:
        return [
            "\n".join(
                [
                    " ".join(q.split()),
                    *(r["detail"] for r in state.sql(f"EXPLAIN QUERY PLAN {q}", p)),
                ]
            )
            for q, p in asked
        ]


def assert_quick(db, monkeypatch, tables: set[str], act: Callable[[SqliteState], Any]) -> None:
    """No statement looks through a whole table or sorts it. A walk along an
    index is fine: it stops at the page's last row."""
    for plan in plans(db, monkeypatch, tables, act):
        query, *steps = plan.splitlines()
        aliases = "|".join(sorted({*tables, "t", "a", "l", "o", "r"}))
        for step in steps:
            looks_through = re.match(rf"SCAN ({aliases})\b(?!.*USING)", step)
            assert not looks_through and "FOR ORDER BY" not in step, plan


# ---- rows that are pruned every day ----------------------------------------------------


def test_every_row_that_points_to_a_pruned_one_is_found_by_an_index(db):
    missing = []
    with SqliteState(db) as state:
        tables = [r["name"] for r in state.sql("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            indexed = {
                state.sql(f"PRAGMA index_info('{i['name']}')")[0]["name"]
                for i in state.sql(f"PRAGMA index_list('{table}')")
                if not i["partial"]
            }
            for key in state.sql(f"PRAGMA foreign_key_list('{table}')"):
                if key["table"] in PRUNED_EVERY_DAY and key["from"] not in indexed:
                    missing.append(f"{table}.{key['from']} -> {key['table']}")
    assert missing == []


def _seed_notifications(state: SqliteState, rows: int) -> None:
    """``rows`` notifications, one of ten past the 180 days."""
    state.execute(
        "INSERT INTO users (id, email, display_name, role, status, password_hash, created_at)"
        " VALUES ('u1', 'u1@example.com', 'U', 'trader', 'active', 'x', '2025-01-01')"
    )
    numbers = f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {rows})"
    when = f"CASE WHEN i <= {rows // 10} THEN '2026-01-01T00:00:00+00:00' ELSE '2026-12-20' END"
    with state.transaction():
        state.execute(
            "INSERT INTO alerts (id, level, title, message, created_at, user_id, category)"
            f" {numbers} SELECT i, 'info', 't', 'm', {when}, 'u1', 'system' FROM n"
        )
        state.execute(
            "INSERT INTO notification_outbox (id, user_id, category, level, urgency, title, body,"
            f" alert_id, created_at) {numbers}"
            f" SELECT i, 'u1', 'system', 'info', 'normal', 't', 'b', i, {when} FROM n"
        )
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, status,"
            f" next_attempt_at, created_at, updated_at) {numbers}"
            f" SELECT i, 'u1', 'email', 'sent', {when}, {when}, {when} FROM n"
        )


def test_the_clean_up_of_old_notifications_never_keeps_other_writers_waiting(db, monkeypatch):
    """A backlog goes in short writes, whatever its length."""
    writes: list[int] = []
    real = SqliteState.transaction

    def counted(self):
        writes.append(1)
        return real(self)

    with SqliteState(db) as state:
        _seed_notifications(state, 20_000)
        monkeypatch.setattr(SqliteState, "transaction", counted)
        out = prune_notifications(state, OutboxSettings(), now=NOW)
        assert out == {"outbox": 2_000, "deliveries": 2_000, "feed": 2_000}
        left = state.sql("SELECT COUNT(*) AS n FROM alerts")[0]["n"]
    assert left == 18_000
    assert len(writes) == 10  # four full batches and an empty one for each kind


# ---- the list of trading runs ----------------------------------------------------------


@pytest.fixture
def ctx(db, tmp_path):
    base = Settings()
    context = AppContext(
        base.model_copy(
            update={
                "lake": base.lake.model_copy(update={"path": tmp_path / "lake.duckdb"}),
                "state": base.state.model_copy(update={"path": db}),
            }
        )
    )
    yield context
    context.close()


def _tick_service(ctx) -> TickService:
    runner = SimpleNamespace(register=lambda *a, **kw: None)
    return TickService(ctx, orders=None, runner=runner)  # type: ignore[arg-type]


RUN_READERS: dict[str, Callable[[Any, SqliteState], Any]] = {
    "the trading runs page": lambda ctx, s: _tick_service(ctx).list(
        Scope.service("system"), limit=10, offset=0
    ),
    "the trading runs of one status": lambda ctx, s: _tick_service(ctx).list(
        Scope.service("system"), status="ok", limit=10, offset=0
    ),
    "the schedule on Today": lambda ctx, s: outside_trading_runs(s, job_name="tick", limit=1),
    "the held orders on Today": lambda ctx, s: _dropped_buys(s, set()),
    "why a strategy's figures are old": lambda ctx, s: FigureReader._read_runs(
        SimpleNamespace(_runs=None, _read_halt=lambda: None, _state=s)  # type: ignore[arg-type]
    ),
}


@pytest.mark.parametrize("name", RUN_READERS)
def test_the_newest_trading_runs_are_read_without_sorting_every_run(db, ctx, monkeypatch, name):
    """Each row carries its summary, so a sort moves all of them."""
    found = [
        plan
        for plan in plans(db, monkeypatch, {"tick_runs"}, lambda s: RUN_READERS[name](ctx, s))
        if "ORDER BY" in plan
    ]
    assert found
    for plan in found:
        assert "FOR ORDER BY" not in plan, plan
        assert "idx_tick_runs_started" in plan, plan


# ---- the audit log ---------------------------------------------------------------------

AUDIT_READERS: dict[str, Callable[[SqliteState], Any]] = {
    "a refused token": lambda s: AuthService._audit_expiry(
        s, {"id": "tok_1", "user_id": "u1", "name": "n", "expires_at": "2026-01-01"}
    ),
    "who ended a subscription": lambda s: _system_ended(s, "sub_1"),
    "who set a halt": lambda s: _sources(s, SimpleNamespace(id=1)),  # type: ignore[arg-type]
    "the last failed backup": _last_failure,
}


@pytest.mark.parametrize("name", AUDIT_READERS)
def test_the_audit_log_is_searched_by_an_index(db, monkeypatch, name):
    """It is never pruned, so a search through all of it only gets slower."""
    assert_quick(db, monkeypatch, {"audit_log"}, AUDIT_READERS[name])


def test_every_search_of_the_audit_log_by_action_or_target_has_an_index(db):
    """The shapes its readers use."""
    with SqliteState(db) as state:
        for where in (
            "action = 'x' AND target_id = 'y'",
            "action = 'x' ORDER BY id DESC LIMIT 1",
            "action IN ('x', 'y') AND target_kind = 'k' AND target_id = 'z' ORDER BY id",
            "target_kind = 'k' AND target_id = 'z' ORDER BY id",
            "action = 'x' AND target_kind = 'k' AND target_id IS NOT NULL ORDER BY id",
        ):
            plan = state.sql(f"EXPLAIN QUERY PLAN SELECT actor FROM audit_log WHERE {where}")
            steps = [r["detail"] for r in plan]
            assert steps[0].startswith("SEARCH audit_log USING"), (where, steps)
            assert not any("FOR ORDER BY" in s for s in steps), (where, steps)

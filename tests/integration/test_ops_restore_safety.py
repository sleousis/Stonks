"""A restore brings old state back safely: sessions end (REQ-ACCT-OPS-8),
deletions made after the backup are replayed (REQ-QUAL-PRIV-4), books at a
broker stay halted until a reconcile passes (REQ-OPS-BAK-18), and
``known_at`` and every ``_versions`` row survive unchanged
(REQ-OPS-BAK-19, P12)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

from stonks.accounts import Role, UserRepository
from stonks.accounts.erasure import AccountErasure
from stonks.ops.backup import DataPaths, create_backup
from stonks.ops.restore import restore_backup
from stonks.production.halts import (
    clear_halt,
    list_halts,
    sync_operational_halt,
    trip_halt,
)
from stonks.production.health import HealthCheck, HealthReport
from stonks.production.restore_halts import (
    RESTORE_ACTOR,
    halt_live_books,
    restore_halt_blockers,
)
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _fresh, _seed

T0 = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)


def _iso(ts: datetime) -> str:
    return ts.isoformat(timespec="seconds")


def _session(state: SqliteState, sid: str, user_id: str, *, verified: bool) -> None:
    state.execute(
        "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
        " expires_at, mfa_verified_at) VALUES (?, ?, 'c', ?, ?, ?, ?)",
        [
            sid,
            user_id,
            _iso(T0),
            _iso(T0),
            _iso(T0 + timedelta(days=7)),
            _iso(T0) if verified else None,
        ],
    )


def _person(state: SqliteState, email: str) -> str:
    return (
        UserRepository(state)
        .create(
            display_name=email.split("@")[0], role=Role.TRADER, actor="service:test", email=email
        )
        .id
    )


def _stage(state: SqliteState, portfolio_id: str, stage: str, *, was: str = "sim_paper") -> None:
    direction = "demote" if stage == "sim_paper" else "promote"
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES (?, ?, ?, ?, 'u', 'test', '{}', ?)",
        [portfolio_id, was, stage, direction, _iso(T0)],
    )
    state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [stage, portfolio_id])


def _book(state: SqliteState, owner: str, name: str, stage: str | None = None) -> str:
    from stonks.accounts import PortfolioRepository, Scope

    scope = Scope.for_user(UserRepository(state).get(owner))
    pid = PortfolioRepository(state).create(scope, name=name).id
    if stage:
        _stage(state, pid, stage)
    return pid


# ---- sessions (REQ-ACCT-OPS-8) -------------------------------------------------------


def test_restore_ends_every_session_and_pending_session(tmp_path):
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        uid = _person(state, "a@example.com")
        _session(state, "full", uid, verified=True)
        _session(state, "pending", uid, verified=False)
    backup = create_backup(src, tmp_path / "backups")

    dst = _fresh(tmp_path / "restored")
    result = restore_backup(backup, dst, now=T0 + timedelta(days=1))

    assert result.secured.sessions_ended == 2
    with SqliteState(dst.state) as state:
        rows = state.sql("SELECT id_hash, revoked_at FROM sessions ORDER BY id_hash")
    assert [(r["id_hash"], r["revoked_at"]) for r in rows] == [
        ("full", _iso(T0 + timedelta(days=1))),
        ("pending", _iso(T0 + timedelta(days=1))),
    ]


# ---- deletions (REQ-QUAL-PRIV-4) -----------------------------------------------------


def _deleted_after_backup(tmp_path: Path) -> tuple[DataPaths, Path, str, str]:
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        gone = _person(state, "gone@example.com")
        kept = _person(state, "kept@example.com")
        _session(state, "s-gone", gone, verified=True)
    backup = create_backup(src, tmp_path / "backups")
    with SqliteState(src.state) as state:
        AccountErasure(state).erase(gone, actor=f"user:{gone}", by="self")
    return src, backup, gone, kept


def _user(path: Path, uid: str) -> dict:
    with SqliteState(path) as state:
        return dict(state.sql("SELECT * FROM users WHERE id = ?", [uid])[0])


def test_a_force_restore_replays_deletions_from_the_data_it_moves_aside(tmp_path):
    src, backup, gone, kept = _deleted_after_backup(tmp_path)
    assert _user(src.state, gone)["deleted_at"] is not None

    result = restore_backup(backup, src, force=True, now=T0)

    assert result.secured.deletions_replayed == [gone]
    back = _user(src.state, gone)
    assert back["email"] is None and back["deleted_at"] is not None
    assert back["status"] == "disabled"
    assert _user(src.state, kept)["email"] == "kept@example.com"
    with SqliteState(src.state) as state:
        assert (
            state.sql("SELECT COUNT(*) AS n FROM sessions WHERE user_id = ?", [gone])[0]["n"] == 0
        )
        [row] = state.sql(
            "SELECT actor, details_json FROM audit_log WHERE action = 'account.deleted'"
            " AND target_id = ? ORDER BY id DESC LIMIT 1",
            [gone],
        )
    assert row["actor"] == RESTORE_ACTOR and "restore_replay" in row["details_json"]


def test_a_staged_restore_replays_deletions_from_the_live_state(tmp_path):
    src, backup, gone, _ = _deleted_after_backup(tmp_path)
    dst = _fresh(tmp_path / "staged")

    result = restore_backup(backup, dst, now=T0, deletions_from=src.state)

    assert result.secured.deletions_replayed == [gone]
    assert _user(dst.state, gone)["email"] is None


def test_a_deletion_is_replayed_even_for_a_book_at_a_broker(tmp_path):
    """The live-portfolio check guards a first deletion only: the person
    was already erased once."""
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        gone = _person(state, "gone@example.com")
        pf = _book(state, gone, "Live", stage="live_small")
    backup = create_backup(src, tmp_path / "backups")
    with SqliteState(src.state) as state:
        _stage(state, pf, "sim_paper", was="live_small")
        AccountErasure(state).erase(gone, actor=f"user:{gone}", by="self")

    result = restore_backup(backup, src, force=True, now=T0)
    assert result.secured.deletions_replayed == [gone]


# ---- purged chats (CHAT-PRIV-11) -----------------------------------------------------


def _chat_row(state: SqliteState, cid: str, owner: str) -> None:
    state.execute(
        "INSERT INTO assistant_conversations (id, owner_id, title, created_at, updated_at)"
        " VALUES (?, ?, 'chat', ?, ?)",
        [cid, owner, _iso(T0), _iso(T0)],
    )
    state.execute(
        "INSERT INTO assistant_messages (conversation_id, role, content, created_at)"
        " VALUES (?, 'user', 'private words', ?)",
        [cid, _iso(T0)],
    )


def _purged_after_backup(tmp_path: Path) -> tuple[DataPaths, Path, str]:
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        owner = _person(state, "chat@example.com")
        _chat_row(state, "conv_gone", owner)
        _chat_row(state, "conv_kept", owner)
    backup = create_backup(src, tmp_path / "backups")
    with SqliteState(src.state) as state:
        state.execute(
            "INSERT INTO assistant_purges (conversation_id, owner_id, purged_at, counts_json)"
            " VALUES ('conv_gone', ?, ?, '{\"messages\": 1}')",
            [owner, _iso(T0 + timedelta(hours=1))],
        )
        state.execute("DELETE FROM assistant_conversations WHERE id = 'conv_gone'")
    return src, backup, owner


def _chats(path: Path) -> set[str]:
    with SqliteState(path) as state:
        return {r["id"] for r in state.sql("SELECT id FROM assistant_conversations")}


def test_a_restore_purges_again_the_chats_purged_after_the_backup(tmp_path):
    src, backup, _ = _purged_after_backup(tmp_path)
    dst = _fresh(tmp_path / "staged")

    result = restore_backup(backup, dst, now=T0, deletions_from=src.state)

    assert result.secured.purged_chats_back == 1
    assert result.secured.purged_chats_kept is False
    assert _chats(dst.state) == {"conv_kept"}
    with SqliteState(dst.state) as state:
        assert not state.sql("SELECT 1 FROM assistant_messages WHERE conversation_id = 'conv_gone'")
        assert state.sql("SELECT 1 FROM assistant_purges WHERE conversation_id = 'conv_gone'")


def test_an_admin_can_confirm_bringing_purged_chats_back(tmp_path):
    src, backup, _ = _purged_after_backup(tmp_path)
    dst = _fresh(tmp_path / "staged")

    result = restore_backup(backup, dst, now=T0, deletions_from=src.state, keep_purged_chats=True)

    assert result.secured.purged_chats_back == 1 and result.secured.purged_chats_kept is True
    assert _chats(dst.state) == {"conv_gone", "conv_kept"}


def test_a_restore_closes_every_chat_share_link(tmp_path):
    """A link stopped after the backup must not open again (CHAT-LIST-9)."""
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        owner = _person(state, "chat@example.com")
        _chat_row(state, "conv_shared", owner)
        state.execute(
            "INSERT INTO assistant_chat_shares (id, conversation_id, owner_id, token_hash,"
            " frozen_json, created_at) VALUES ('share_1', 'conv_shared', ?, 'hash', '{}', ?)",
            [owner, _iso(T0)],
        )
    backup = create_backup(src, tmp_path / "backups")
    dst = _fresh(tmp_path / "staged")

    result = restore_backup(backup, dst, now=T0, deletions_from=src.state)

    assert result.secured.share_links_closed == 1
    assert _chats(dst.state) == {"conv_shared"}
    with SqliteState(dst.state) as state:
        assert not state.sql("SELECT 1 FROM assistant_chat_shares")


# ---- live books (REQ-OPS-BAK-18) ----------------------------------------------------


def test_restore_halts_every_book_at_a_broker_and_no_simulated_one(tmp_path):
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        owner = _person(state, "o@example.com")
        paper = _book(state, owner, "Broker paper", stage="broker_paper")
        live = _book(state, owner, "Live", stage="live_small")
        sim = _book(state, owner, "Sim")
        # an open buys-only drift halt is made to stop sells too
        trip_halt(state, "broker_drift", reason="drift", actor="t", portfolio_id=live)
    backup = create_backup(src, tmp_path / "backups")

    dst = _fresh(tmp_path / "restored")
    result = restore_backup(backup, dst, now=T0)

    assert sorted(h.portfolio_id for h in result.secured.halted) == sorted([paper, live])
    with SqliteState(dst.state) as state:
        halts = {h.portfolio_id: h for h in list_halts(state) if h.portfolio_id}
    assert set(halts) == {paper, live}
    assert all(h.halt == "all" and h.kind == "broker_drift" for h in halts.values())
    assert sim not in halts


def test_a_restore_halt_waits_for_a_clean_reconcile_and_old_tickets(tmp_path):
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        state.migrate()
        owner = _person(state, "o@example.com")
        pf = _book(state, owner, "Broker paper", stage="broker_paper")
        [halt] = halt_live_books(state, backup_id="stonks-x")
        h = next(x for x in list_halts(state) if x.id == halt.halt_id)
        since = datetime.fromisoformat(
            state.sql(
                "SELECT created_at FROM audit_log WHERE action = 'restore.halt'"
                " ORDER BY id DESC LIMIT 1"
            )[0]["created_at"]
        )
        before, after = since - timedelta(hours=1), since + timedelta(minutes=5)

        def report(rid: str, taken: datetime, status: str) -> None:
            state.execute(
                "INSERT INTO reconcile_reports (id, portfolio_id, kind, as_of, taken_at, status)"
                " VALUES (?, ?, 'adhoc', ?, ?, ?)",
                [rid, pf, taken.date().isoformat(), _iso(taken), status],
            )

        def ticket(tid: str, created: datetime, status: str) -> None:
            state.execute(
                "INSERT INTO order_tickets (id, portfolio_id, as_of, client_id, ticker, side,"
                " quantity, order_json, status, submit_after, expires_at, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, 'AAA.US', 'buy', 1, '{}', ?, ?, ?, ?, ?)",
                [tid, pf, date(2026, 12, 9).isoformat(), f"c-{tid}", status] + [_iso(created)] * 4,
            )

        assert any("no clean reconcile" in p for p in restore_halt_blockers(state, h))
        report("rec_old", before, "clean")
        assert any("no clean reconcile" in p for p in restore_halt_blockers(state, h))
        report("rec_drift", after, "drift")
        assert any("no clean reconcile" in p for p in restore_halt_blockers(state, h))
        report("rec_new", after + timedelta(minutes=1), "clean")
        assert restore_halt_blockers(state, h) == []

        ticket("tkt_old", before, "approved")
        ticket("tkt_new", after, "awaiting_approval")
        [problem] = restore_halt_blockers(state, h)
        assert "tkt_old" in problem and "tkt_new" not in problem
        state.execute(
            "UPDATE order_tickets SET status = 'rejected', decision_reason = 'restore'"
            " WHERE id = 'tkt_old'"
        )
        assert restore_halt_blockers(state, h) == []

        # another halt on the same book is not held to this
        other, _ = trip_halt(state, "drawdown", reason="dd", actor="t", portfolio_id=pf)
        report("rec_bad", after + timedelta(minutes=2), "drift")
        assert restore_halt_blockers(state, other) == []


def test_open_halts_come_back_and_buys_wait_for_a_health_check(tmp_path):
    """REQ-PORT-CC-10."""
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        owner = _person(state, "o@example.com")
        book = _book(state, owner, "Sim")
        open_, _ = trip_halt(state, "drawdown", reason="dd", actor="t", portfolio_id=book)
        kill, _ = trip_halt(
            state, "kill", reason="away", actor="t", scope="user", user_id=owner, halt="all"
        )
    backup = create_backup(src, tmp_path / "backups")
    with SqliteState(src.state) as state:  # both ended after the backup
        clear_halt(state, open_.id, actor="t", reason="ok")
        clear_halt(state, kill.id, actor="t", reason="ok")

    dst = _fresh(tmp_path / "restored")
    result = restore_backup(backup, dst, now=T0)

    with SqliteState(dst.state) as state:
        halts = {h.id: h for h in list_halts(state)}
        assert halts[open_.id] == open_ and halts[kill.id] == kill
        held = halts.pop(result.secured.health_halt_id)
        assert set(halts) == {open_.id, kill.id}
        assert (held.kind, held.scope, held.halt) == ("operational", "global", "buys")
        # nobody clears it by hand: a health check ends it
        [problem] = restore_halt_blockers(state, held)
        assert "health check" in problem

        failing = HealthReport([HealthCheck("freshness:A.US", False, "old")], datetime.now(UTC))
        assert sync_operational_halt(state, failing) == held
        passing = HealthReport([HealthCheck("freshness:A.US", True, "ok")], datetime.now(UTC))
        assert sync_operational_halt(state, passing) is None
        assert {h.id for h in list_halts(state)} == {open_.id, kill.id}


def test_an_operational_halt_in_the_backup_stays_as_it_was(tmp_path):
    """REQ-PORT-CC-10: not opened twice, and it keeps its own reason."""
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        before, _ = trip_halt(
            state, "operational", reason="health: stuck_ticks", actor="t", scope="global"
        )
    backup = create_backup(src, tmp_path / "backups")
    dst = _fresh(tmp_path / "restored")
    result = restore_backup(backup, dst, now=T0)
    with SqliteState(dst.state) as state:
        assert list_halts(state) == [before]
    assert result.secured.health_halt_id == before.id


# ---- point in time (REQ-OPS-BAK-19) -------------------------------------------------


def _versions(lake: DuckDBLake) -> dict[str, list[tuple]]:
    names = [t for t in lake.tables() if t.endswith("_versions")]
    out = {}
    for name in sorted(names):
        df = lake.sql(f"SELECT * FROM {name}")
        out[name] = sorted(map(tuple, df.astype(str).itertuples(index=False)))
    return out


def test_restore_keeps_known_at_and_every_versions_row(tmp_path):
    from stonks.ingest.schemas import MacroIndicatorRow

    src = _seed(tmp_path / "data")
    first, revised = datetime(2026, 1, 5), datetime(2026, 3, 5)
    row = MacroIndicatorRow(
        country_iso="USA",
        indicator="real_gdp_total",
        observation_date=date(2025, 1, 1),
        period="annual",
        value=100.0,
    )
    with DuckDBLake(src.lake) as lake:
        lake.upsert_macro_indicators(pd.DataFrame([row.model_dump()]), known_at=first)
        lake.upsert_macro_indicators(
            pd.DataFrame([row.model_copy(update={"value": 101.0}).model_dump()]), known_at=revised
        )
        before = _versions(lake)
        pit_before = lake.get_macro_series_versions("USA", "real_gdp_total")
    assert before["macro_indicators_versions"], "the seed wrote versions"
    backup = create_backup(src, tmp_path / "backups")

    dst = _fresh(tmp_path / "restored")
    restore_backup(backup, dst, now=T0)

    with DuckDBLake(dst.lake, read_only=True) as lake:
        assert _versions(lake) == before
        pit_after = lake.get_macro_series_versions("USA", "real_gdp_total")
    pd.testing.assert_frame_equal(pit_before, pit_after)

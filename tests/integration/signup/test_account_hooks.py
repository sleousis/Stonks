"""Account deletion and data export through the account data hooks
(REQ-QUAL-XA-2, REQ-QUAL-XA-3, REQ-ACCT-ID-11, REQ-ACCT-REG-9,
REQ-ACCT-REG-10, REQ-QUAL-OPEN-15, REQ-QUAL-OPEN-16, REQ-BOOKS-SEC-4)."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role
from stonks.accounts.data_export import DataExportService
from stonks.accounts.deletion import AccountDeletion
from stonks.accounts.erasure import AccountErasure, ErasureRefused
from stonks.accounts.hooks.base import AccountDataHook, account_hooks, claimed_tables
from stonks.app.errors import RateLimitedError
from stonks.options.live.strategy_runs import start_run
from stonks.store.state import SqliteState
from tests.fixtures.option_evidence import write_evidence
from tests.integration.auth.helpers import add_user

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
TS = NOW.isoformat(timespec="seconds")


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def factory(db):
    @contextmanager
    def make():
        with SqliteState(db) as state:
            yield state

    return make


def _seed(state: SqliteState, uid: str) -> None:
    """One row in each area a person touches: a follow, a working paper
    order, a waiting ticket, a token, a session, a device, Telegram, a
    calendar feed, journal text of every kind, a playbook, an import and a
    cash-flow note."""
    rows: list[tuple[str, list[object]]] = [
        (
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
            " VALUES ('pf_t', ?, 'My paper book', 'simulated', ?)",
            [uid, TS],
        ),
        (
            "INSERT INTO strategies (id, class_path, params_json, status, created_at,"
            " updated_at) VALUES ('bh', 'm:C', '{}', 'active', ?, ?)",
            [TS, TS],
        ),
        (
            "INSERT INTO subscriptions (id, user_id, strategy_id, mode, portfolio_id,"
            " created_at, updated_at) VALUES ('sub_1', ?, 'bh', 'paper', 'pf_t', ?, ?)",
            [uid, TS, TS],
        ),
        (
            "INSERT INTO orders (client_id, strategy_id, ticker, side, quantity, order_type,"
            " status, created_at, updated_at, portfolio_id) VALUES ('o_work', 'bh', 'AAPL.US',"
            " 'buy', 10, 'limit', 'pending', ?, ?, 'pf_t')",
            [TS, TS],
        ),
        (
            "INSERT INTO orders (client_id, strategy_id, ticker, side, quantity, order_type,"
            " status, created_at, updated_at, portfolio_id) VALUES ('o_done', 'bh', 'MSFT.US',"
            " 'buy', 5, 'market', 'filled', ?, ?, 'pf_t')",
            [TS, TS],
        ),
        (
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('o_done', 'MSFT.US', 5, 100, 0, ?, 'pf_t')",
            [TS],
        ),
        (
            "INSERT INTO order_tickets (id, portfolio_id, as_of, client_id, ticker, side,"
            " quantity, order_json, status, submit_after, expires_at, created_at, updated_at)"
            " VALUES ('tkt_1', 'pf_t', '2026-12-06', 'o_tkt', 'AAPL.US', 'buy', 3, '{}',"
            " 'awaiting_approval', ?, ?, ?, ?)",
            [TS, TS, TS, TS],
        ),
        (
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at)"
            " VALUES ('tok_1', ?, 'laptop', 'h1', 'read', ?)",
            [uid, TS],
        ),
        (
            "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at, expires_at)"
            " VALUES ('ses_1', ?, 'c', ?, ?, ?)",
            [uid, TS, TS, TS],
        ),
        (
            "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, created_at)"
            " VALUES ('push_1', ?, 'https://push.example/1', 'k', 'a', ?)",
            [uid, TS],
        ),
        ("INSERT INTO telegram_links (chat_id, user_id, linked_at) VALUES ('42', ?, ?)", [uid, TS]),
        (
            "INSERT INTO calendar_feeds (id, user_id, token_hash, created_at)"
            " VALUES ('cf_1', ?, 'th', ?)",
            [uid, TS],
        ),
        (
            "INSERT INTO journal_playbooks (id, owner_id, name, created_at, updated_at)"
            " VALUES ('pb_1', ?, 'Breakouts', ?, ?)",
            [uid, TS, TS],
        ),
        (
            "INSERT INTO journal_subject_notes (id, owner_id, subject_kind, subject, body,"
            " created_by, created_at) VALUES ('jnote_1', ?, 'ticker', 'AAPL.US',"
            " 'a saved answer', ?, ?)",
            [uid, f"user:{uid}", TS],
        ),
        (
            "INSERT INTO journal_notes (portfolio_id, order_client_id, note, created_at,"
            " updated_at, author) VALUES ('pf_t', 'o_done', 'my cousin said so', ?, ?, ?)",
            [TS, TS, f"user:{uid}"],
        ),
        (
            "INSERT INTO journal_day_notes (portfolio_id, day, plan, review, updated_by,"
            " updated_at) VALUES ('pf_t', '2026-12-05', 'wait for the open',"
            " 'I chased the move', ?, ?)",
            [f"user:{uid}", TS],
        ),
        (
            "INSERT INTO trade_review_versions (portfolio_id, trade_id, version, review,"
            " saved_by, saved_at) VALUES ('pf_t', 1, 1, 'sold too early', ?, ?)",
            [f"user:{uid}", TS],
        ),
        (
            "INSERT INTO journal_review_images (id, portfolio_id, trade_id, content_type,"
            " size_bytes, data, created_by, created_at) VALUES ('img_1', 'pf_t', 1,"
            " 'image/png', 4, X'89504E47', ?, ?)",
            [f"user:{uid}", TS],
        ),
        (
            "INSERT INTO broker_connections (id, user_id, provider, created_at, updated_at)"
            " VALUES ('con_csv', ?, 'csv', ?, ?)",
            [uid, TS, TS],
        ),
        (
            "INSERT INTO statement_imports (id, user_id, portfolio_id, connection_id,"
            " mapping_json, rows_total, rows_added, rows_duplicate, rows_skipped, created_at)"
            " VALUES ('imp_1', ?, 'pf_t', 'con_csv', '{}', 1, 1, 0, 0, ?)",
            [uid, TS],
        ),
        (
            "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, note,"
            " created_at, created_by) VALUES ('pf_t', '2026-12-01', 'deposit', 1000,"
            " 'my bonus', ?, ?)",
            [TS, f"user:{uid}"],
        ),
    ]
    for sql, params in rows:
        state.execute(sql, params)


def _count(state: SqliteState, sql: str, params: list[object]) -> int:
    return int(state.sql(sql, params)[0][0])


# ---- the registry ------------------------------------------------------------------------


def test_every_area_has_a_hook_found_by_discovery():
    """REQ-QUAL-XA-2, -3: the areas the rows name are hook modules."""
    areas = {h.area for h in account_hooks()}
    assert {
        "notify",
        "assistant",
        "journal",
        "universes",
        "screener",
        "imports",
        "connections",
        "follows",
        "working_orders",
    } <= areas
    order = [h.area for h in account_hooks()]
    assert order.index("follows") < order.index("working_orders") < order.index("identity")


def test_every_table_with_a_person_column_belongs_to_a_hook(db):
    """A new table with ``user_id`` or ``owner_id`` must be named by a
    hook, so deletion and export never forget it."""
    claimed = claimed_tables(account_hooks())
    missing = []
    with SqliteState(db) as state:
        for row in state.sql(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ):
            cols = {c["name"] for c in state.sql(f"PRAGMA table_info('{row['name']}')")}
            if {"user_id", "owner_id"} & cols and row["name"] not in claimed:
                missing.append(row["name"])
    assert missing == []


def test_a_person_who_leaves_has_no_options_strategy_running(db, factory, tmp_path):
    """REQ-LEAD-OPT-1: the run stops at the request, and the export holds
    the run, its days and the backtests behind it."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        run = start_run(state, "pf_t", "vertical_spread", {}, ["AAPL.US"], actor=f"user:{uid}")
        write_evidence(
            state, run.id, "pf_t", uid, run.strategy, dict(run.params), list(run.underlyings)
        )
    svc = DataExportService(factory, data_dir=lambda: tmp_path, clock=lambda: NOW)
    with zipfile.ZipFile(io.BytesIO(svc.build(uid))) as zf:
        assert [r["id"] for r in json.loads(zf.read("option_strategy_runs.json"))] == [run.id]
        assert len(json.loads(zf.read("option_strategy_days.json"))) == 20
        assert len(json.loads(zf.read("option_backtests.json"))) == 1
    with SqliteState(db) as state:
        AccountErasure(state, clock=lambda: NOW).erase(uid, actor=f"user:{uid}", by="self")
        row = state.sql("SELECT status, stop_reason FROM option_strategy_runs")[0]
        assert tuple(row) == ("stopped", "stopped: the account was deleted")


def test_erasure_and_export_call_every_hook(db, factory, tmp_path, monkeypatch):
    uid = add_user(db, "t@example.com", Role.TRADER)
    calls: list[str] = []

    class Probe(AccountDataHook):
        area = "probe"

        def erase(self, ctx):
            calls.append(f"erase:{ctx.user_id}")

        def export(self, ctx):
            calls.append(f"export:{ctx.user_id}")
            return {"probe": [{"seen": True}]}

    hooks = (*account_hooks(), Probe())
    monkeypatch.setattr("stonks.accounts.erasure.account_hooks", lambda: hooks)
    monkeypatch.setattr("stonks.accounts.data_export.account_hooks", lambda: hooks)
    svc = DataExportService(factory, data_dir=lambda: tmp_path, clock=lambda: NOW)
    with zipfile.ZipFile(io.BytesIO(svc.build(uid))) as zf:
        assert json.loads(zf.read("probe.json")) == [{"seen": True}]
    with SqliteState(db) as state:
        AccountErasure(state, clock=lambda: NOW).erase(uid, actor=f"user:{uid}", by="self")
        details = state.sql("SELECT details_json FROM audit_log WHERE action = 'account.deleted'")[
            0
        ]["details_json"]
    assert calls == [f"export:{uid}", f"erase:{uid}"]
    assert "probe" in json.loads(details)["areas"]


# ---- deletion ----------------------------------------------------------------------------


def test_deletion_stops_trading_first_and_revokes_every_way_in(db, tmp_path):
    """REQ-ACCT-REG-9, REQ-QUAL-OPEN-15: follows off, working paper orders
    and waiting tickets cancelled, tokens revoked, sessions, devices,
    Telegram and calendar links gone. Filled orders and fills stay."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path).erase(
            uid, actor=f"user:{uid}", by="self"
        )
        assert _count(state, "SELECT COUNT(*) FROM subscriptions WHERE user_id = ?", [uid]) == 0
        work = state.sql("SELECT status, status_reason FROM orders WHERE client_id = 'o_work'")[0]
        assert work["status"] == "cancelled" and "deleted" in work["status_reason"]
        assert state.sql("SELECT status FROM orders WHERE client_id = 'o_done'")[0][0] == "filled"
        assert _count(state, "SELECT COUNT(*) FROM fills WHERE portfolio_id = 'pf_t'", []) == 1
        ticket = state.sql("SELECT status FROM order_tickets WHERE id = 'tkt_1'")[0]
        assert ticket["status"] == "cancelled"
        token = state.sql("SELECT revoked_at FROM api_tokens WHERE id = 'tok_1'")[0]
        assert token["revoked_at"] == TS
        for table in ("sessions", "push_subscriptions", "telegram_links", "calendar_feeds"):
            n = _count(state, f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", [uid])
            assert n == 0, table


def test_deletion_erases_reviews_playbooks_imports_and_flow_notes(db, tmp_path):
    """REQ-BOOKS-SEC-4: journal reviews (day notes and review images),
    playbooks, notes, imports and cash-flow notes go; audit rows stay under
    the pseudonymous id."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path).erase(
            uid, actor="user:usr_owner", by="admin", reason="asked by email"
        )
        for table in (
            "journal_note_versions",
            "journal_notes",
            "journal_day_notes",
            "journal_review_images",
            "trade_review_versions",
        ):
            n = _count(state, f"SELECT COUNT(*) FROM {table} WHERE portfolio_id = 'pf_t'", [])
            assert n == 0, table
        assert (
            _count(state, "SELECT COUNT(*) FROM journal_playbooks WHERE owner_id = ?", [uid]) == 0
        )
        assert (
            _count(state, "SELECT COUNT(*) FROM journal_subject_notes WHERE owner_id = ?", [uid])
            == 0
        )
        assert _count(state, "SELECT COUNT(*) FROM statement_imports WHERE user_id = ?", [uid]) == 0
        flow = state.sql("SELECT note, amount FROM portfolio_cash_flows")[0]
        assert flow["note"] is None and flow["amount"] == 1000
        audit = state.sql(
            "SELECT target_id, details_json FROM audit_log WHERE action = 'account.deleted'"
        )[0]
    assert audit["target_id"] == uid
    assert json.loads(audit["details_json"])["reason"] == "asked by email"


def test_broker_connections_and_credentials_go_and_the_portfolio_stays(db):
    """The connection holds the broker's handle for the person and a sealed
    credential. The portfolio it fed stays for the records."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, label, external_user_id,"
            " created_at, updated_at) VALUES ('con_1', ?, 'snaptrade', 'My IRA', 'ext-77', ?, ?)",
            [uid, TS, TS],
        )
        state.execute(
            "INSERT INTO broker_credentials (connection_id, key_id, ciphertext, created_at)"
            " VALUES ('con_1', 'k1', 'sealed', ?)",
            [TS],
        )
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, broker_connection_id,"
            " created_at)"
            " VALUES ('pf_b', ?, 'IBKR', 'broker', 'con_1', ?)",
            [uid, TS],
        )
        AccountErasure(state, clock=lambda: NOW).erase(uid, actor=f"user:{uid}", by="self")
        assert state.sql("SELECT * FROM broker_credentials") == []
        assert state.sql("SELECT * FROM broker_connections") == []
        assert state.sql("SELECT name FROM portfolios WHERE id = 'pf_b'")[0][0] == "IBKR"


def test_a_live_portfolio_refuses_deletion_with_the_reason(db):
    """REQ-QUAL-OPEN-16: positions or working orders at a broker block it."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
            " VALUES ('pf_live', ?, 'IBKR', 'broker', ?)",
            [uid, TS],
        )
        state.execute(
            "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
            " created_at, updated_at, portfolio_id) VALUES ('o_b', 'AAPL.US', 'buy', 1,"
            " 'limit', 'pending', ?, ?, 'pf_live')",
            [TS, TS],
        )
        with pytest.raises(ErasureRefused) as exc:
            AccountErasure(state, clock=lambda: NOW).erase(uid, actor=f"user:{uid}", by="self")
        assert exc.value.code == "live_portfolio"
        assert "IBKR" in str(exc.value)
        assert exc.value.problem_extensions()["blockers"] == ["IBKR (sim_paper)"]
        # Nothing changed: the order still works and the person is still there.
        assert state.sql("SELECT status FROM orders WHERE client_id = 'o_b'")[0][0] == "pending"
        assert state.sql("SELECT deleted_at FROM users WHERE id = ?", [uid])[0][0] is None


# ---- export ------------------------------------------------------------------------------


def test_the_export_holds_json_and_csv_from_every_hook(db, factory, tmp_path):
    """REQ-QUAL-XA-3, REQ-ACCT-REG-10: JSON and CSV per table, journal and
    universe rows included, no secrets."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        state.execute(
            "INSERT INTO universe_access (universe_id, owner_id, shared, created_at, updated_at)"
            " VALUES ('my_tech', ?, 0, ?, ?)",
            [uid, TS, TS],
        )

    class FakeLake:
        class con:  # stands in for a DuckDB connection
            @staticmethod
            def execute(sql, params):
                assert params == ["my_tech"]

                class Result:
                    @staticmethod
                    def fetchall():
                        return [("my_tech", "list", "My tech", None, "{}", TS, TS)]

                return Result()

    @contextmanager
    def lake():
        yield FakeLake()

    svc = DataExportService(factory, data_dir=lambda: tmp_path, clock=lambda: NOW, lake=lake)
    with zipfile.ZipFile(io.BytesIO(svc.build(uid))) as zf:
        names = set(zf.namelist())
        assert {"journal_day_notes.json", "csv/journal_day_notes.csv"} <= names
        assert {"universe_definitions.json", "csv/universe_definitions.csv"} <= names
        assert {"orders.json", "fills.json", "subscriptions.json"} <= names
        assert "sessions.json" not in names
        tokens = json.loads(zf.read("api_tokens.json"))
        assert "token_hash" not in tokens[0]
        rows = list(csv.DictReader(io.StringIO(zf.read("csv/journal_playbooks.csv").decode())))
        assert rows[0]["name"] == "Breakouts"
        defs = json.loads(zf.read("universe_definitions.json"))
        assert defs[0]["name"] == "My tech"
        assert "24 hours" in zf.read("README.txt").decode()


def test_one_export_a_day_a_24_hour_link_and_a_feed_notice(db, factory, tmp_path):
    """REQ-ACCT-REG-10."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    clock = {"now": NOW}
    published = []
    svc = DataExportService(
        factory,
        data_dir=lambda: tmp_path,
        clock=lambda: clock["now"],
        publish=lambda state, event: published.append(event),
    )
    info = svc.create(uid, actor=f"user:{uid}")
    assert datetime.fromisoformat(info.expires_at) == NOW + timedelta(hours=24)
    with pytest.raises(RateLimitedError) as exc:
        svc.create(uid, actor=f"user:{uid}")
    assert exc.value.retry_after == 24 * 3600
    svc.run(info.id)
    (event,) = published
    assert event.audience.user_ids == (uid,) and "ready" in event.title
    clock["now"] = NOW + timedelta(hours=25)
    from stonks.app.errors import ConflictError

    with pytest.raises(ConflictError):
        svc.download(uid, info.id)
    svc.create(uid, actor=f"user:{uid}")  # a day later a new one may start


def test_a_failed_export_does_not_count_toward_the_day(db, factory, tmp_path):
    uid = add_user(db, "t@example.com", Role.TRADER)
    svc = DataExportService(factory, data_dir=lambda: tmp_path, clock=lambda: NOW)
    info = svc.create(uid, actor=f"user:{uid}")
    with SqliteState(db) as state:
        state.execute("UPDATE account_exports SET status = 'failed' WHERE id = ?", [info.id])
    svc.create(uid, actor=f"user:{uid}")


def test_an_admin_export_is_the_same_file_as_the_persons_own(db, factory, tmp_path):
    """REQ-ACCT-ID-11: same builder, same tables and rows, with an audit
    row naming the admin."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
    svc = DataExportService(factory, data_dir=lambda: tmp_path, clock=lambda: NOW)
    admin = svc.export_for_admin(uid, actor="service:cli")
    with SqliteState(db) as state:
        actions = [r["action"] for r in state.sql("SELECT action FROM audit_log")]
    assert "account.export.admin" in actions
    info = svc.create(uid, actor=f"user:{uid}")
    svc.run(info.id)
    own = svc.download(uid, info.id).read_bytes()

    def tables(blob: bytes) -> dict[str, object]:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            return {
                n: json.loads(zf.read(n))
                for n in zf.namelist()
                # The audit log and the export list differ by the export itself.
                if n.endswith(".json") and n not in ("audit_log.json", "account_exports.json")
            }

    assert tables(admin) == tables(own)


def _guard(state: SqliteState, table: str, event: str) -> None:
    """A later schema change that refuses this write on a personal table."""
    state.execute(
        f"CREATE TRIGGER guard_{table} BEFORE {event} ON {table}"
        " BEGIN SELECT RAISE(ABORT, 'kept'); END"
    )


def _incomplete(state: SqliteState) -> list[list[str]]:
    rows = state.sql(
        "SELECT details_json FROM audit_log WHERE action = 'account.deletion_incomplete'"
        " ORDER BY id"
    )
    return [json.loads(r["details_json"])["tables"] for r in rows]


def test_an_erasure_a_table_refuses_is_not_called_done_and_runs_again(db, tmp_path):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        _guard(state, "journal_playbooks", "DELETE")
        erasure = AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path)
        with pytest.raises(ErasureRefused, match="nothing was deleted yet"):
            erasure.erase(uid, actor="user:usr_owner", by="admin", reason="asked")
        # nothing half done: the person's rows and their address are all there
        user = state.sql("SELECT email, deleted_at, deletion_due_at FROM users WHERE id = ?", [uid])
        assert tuple(user[0]) == ("t@example.com", None, TS)
        assert _count(state, "SELECT COUNT(*) FROM telegram_links WHERE user_id = ?", [uid]) == 1
        assert _count(state, "SELECT COUNT(*) FROM audit_log WHERE action = ?", ["account.deleted"]) == 0  # fmt: skip
        assert _incomplete(state) == [["journal_playbooks"]]

        # the daily cleanup tries again, and says so while it still fails
        deletion = AccountDeletion(state, clock=lambda: NOW, data_dir=tmp_path)
        assert deletion.run_due() == {"erased": 0, "blocked": 1, "failed": 0}
        assert _incomplete(state) == [["journal_playbooks"]] * 2
        state.execute("DROP TRIGGER guard_journal_playbooks")
        assert deletion.run_due() == {"erased": 1, "blocked": 0, "failed": 0}
        assert _count(state, "SELECT COUNT(*) FROM journal_playbooks", []) == 0
        assert state.sql("SELECT email FROM users WHERE id = ?", [uid])[0][0] is None


def test_an_erasure_replayed_after_a_restore_keeps_the_account_closed_until_it_works(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        _guard(state, "telegram_links", "DELETE")
        with pytest.raises(ErasureRefused):
            AccountErasure(state, clock=lambda: NOW).erase(
                uid, actor="service:restore", by="restore_replay", replay=True
            )
        row = state.sql("SELECT status, deletion_due_at FROM users WHERE id = ?", [uid])[0]
        assert tuple(row) == ("disabled", TS)


def test_a_deletion_request_that_cannot_close_every_way_in_changes_nothing(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        _seed(state, uid)
        _guard(state, "api_tokens", "UPDATE")
        with pytest.raises(ErasureRefused, match="nothing was changed"):
            AccountDeletion(state, clock=lambda: NOW).request(uid, actor=f"user:{uid}")
        due = state.sql("SELECT deletion_due_at FROM users WHERE id = ?", [uid])[0][0]
        assert due is None
        assert _count(state, "SELECT COUNT(*) FROM subscriptions WHERE user_id = ?", [uid]) == 1


def test_a_row_another_hook_was_still_holding_goes_in_the_end(db, monkeypatch):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        state.execute("CREATE TABLE a_parent (id INTEGER PRIMARY KEY, user_id TEXT)")
        state.execute("CREATE TABLE b_child (parent INTEGER REFERENCES a_parent(id), user_id TEXT)")
        state.execute("INSERT INTO a_parent VALUES (1, ?)", [uid])
        state.execute("INSERT INTO b_child VALUES (1, ?)", [uid])

        class Parent(AccountDataHook):
            area = "a"
            personal = (("a_parent", "user_id"),)

        class Child(AccountDataHook):
            area = "b"
            personal = (("b_child", "user_id"),)

        monkeypatch.setattr(
            "stonks.accounts.erasure.account_hooks", lambda: (Parent(), Child(), *account_hooks())
        )
        AccountErasure(state, clock=lambda: NOW).erase(uid, actor=f"user:{uid}", by="self")
        assert _count(state, "SELECT COUNT(*) FROM a_parent", []) == 0


def test_the_persons_address_leaves_the_sign_in_tables(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        for email in ("t@example.com", "other@example.com"):
            state.execute(
                "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                " VALUES (?, '203.0.113.9', 'password', 0, ?)",
                [email, TS],
            )
            state.execute(
                "INSERT INTO login_refusals (email, ip, refused_at) VALUES (?, '203.0.113.9', ?)",
                [email, TS],
            )
        AccountErasure(state, clock=lambda: NOW).erase(uid, actor=f"user:{uid}", by="self")
        for table in ("login_attempts", "login_refusals"):
            assert [r[0] for r in state.sql(f"SELECT email FROM {table}")] == ["other@example.com"]


def test_no_table_with_an_email_column_is_forgotten(db):
    """A new table that holds an address must be named by a hook too."""
    claimed = claimed_tables(account_hooks())
    with SqliteState(db) as state:
        tables = [
            r["name"]
            for r in state.sql("SELECT name FROM sqlite_master WHERE type = 'table'")
            if "email" in {c["name"] for c in state.sql(f"PRAGMA table_info('{r['name']}')")}
        ]
    assert {"login_attempts", "login_refusals", "users"} <= set(tables)
    assert [t for t in tables if t not in claimed] == []

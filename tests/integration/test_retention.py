"""The retention job (REQ-QUAL-PRIV-2, REQ-ACCT-AUD-8, REQ-OPS-OBS-11,
REQ-QUAL-OPEN-23, REQ-DATA-QUAL-16) over a real state file and lake."""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from stonks.accounts import Role
from stonks.core.interval import Interval
from stonks.retention import RetentionContext, RetentionSettings, retention_rules, run_retention
from stonks.retention.base import PROTECTED_TABLES, months_before
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
DOCS = Path(__file__).resolve().parents[2] / "docs" / "retention.md"


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb")
    lk.migrate()
    yield lk
    lk.close()


def _run(db, *, lake=None, now=NOW, dry_run=False, published=None, **settings):
    with SqliteState(db) as state:
        ctx = RetentionContext(
            settings=RetentionSettings(**settings),
            now=now,
            state=state,
            lake=lake,
            data_dir=Path(db).parent,
            dry_run=dry_run,
            publish=(published.append if published is not None else None),
        )
        return run_retention(ctx)


def _counts(report, rule):
    return next(o for o in report.outcomes if o.rule == rule).counts


# ---- the table ---------------------------------------------------------------------


def test_no_rule_touches_the_bars():
    for rule in retention_rules():
        assert not set(rule.tables) & PROTECTED_TABLES, rule.id


def test_every_rule_is_in_the_written_retention_table():
    text = DOCS.read_text(encoding="utf-8")
    for rule in retention_rules():
        assert re.search(rf"`{rule.id}`", text), f"{rule.id} missing from docs/retention.md"


def test_records_are_kept_at_least_ten_years():
    with pytest.raises(ValueError):
        RetentionSettings(records_years=5)


def test_months_before_clamps_the_day():
    assert months_before(datetime(2026, 3, 31, tzinfo=UTC), 1) == datetime(2026, 2, 28, tzinfo=UTC)
    assert months_before(datetime(2026, 12, 6, tzinfo=UTC), 24) == datetime(2024, 12, 6, tzinfo=UTC)


# ---- records kept ten years --------------------------------------------------------


def test_audit_log_and_trade_records_are_never_pruned(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        before = state.sql("SELECT COUNT(*) AS n FROM audit_log")[0]["n"]
    report = _run(db, now=NOW + timedelta(days=365 * 30))
    assert _counts(report, "audit_log")["pruned"] == 0
    assert _counts(report, "audit_log")["rows"] == before > 0
    assert _counts(report, "trade_and_tax_records")["pruned"] == 0
    with SqliteState(db) as state:
        assert state.sql("SELECT COUNT(*) AS n FROM audit_log")[0]["n"] >= before
        assert state.sql("SELECT id FROM users WHERE id = ?", [uid])


# ---- logs ----------------------------------------------------------------------------


def test_log_files_older_than_90_days_are_deleted(db, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    old, new, other = logs / "serve.log", logs / "serve.log.1", logs / "notes.txt"
    for p in (old, new, other):
        p.write_text("x")
    stale = (NOW - timedelta(days=91)).timestamp()
    os.utime(old, (stale, stale))
    os.utime(other, (stale, stale))
    dry = _run(db, dry_run=True)
    assert _counts(dry, "log_files")["pruned"] == 1 and old.exists()
    report = _run(db)
    assert _counts(report, "log_files") == {"pruned": 1, "kept": 1}
    assert not old.exists() and new.exists() and other.exists()


# ---- sign-in records ---------------------------------------------------------------


def _ago(days: float) -> str:
    return _iso(NOW - timedelta(days=days))


def _insert(db, table: str, **cols) -> None:
    with SqliteState(db) as state:
        state.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            list(cols.values()),
        )


def _ids(db, table: str, column: str = "id") -> set[str]:
    with SqliteState(db) as state:
        return {r[0] for r in state.sql(f"SELECT {column} FROM {table}")}


def test_old_login_attempts_sessions_and_tokens_are_pruned_and_the_audit_log_stays(db):
    # REQ-ACCT-AUD-6
    uid = add_user(db, "t@example.com", Role.TRADER)
    for email, days in (("old", 91), ("new", 89)):
        _insert(
            db, "login_attempts", email=email, stage="password", success=0, created_at=_ago(days)
        )
    for name, expires, revoked in (
        ("revoked-old", _ago(-5), _ago(91)),
        ("revoked-new", _ago(-5), _ago(89)),
        ("expired-old", _ago(91), None),
        ("live", _ago(-5), None),
    ):
        _insert(
            db,
            "sessions",
            id_hash=name,
            user_id=uid,
            csrf_hash="c",
            created_at=_ago(120),
            last_seen_at=_ago(100),
            expires_at=expires,
            revoked_at=revoked,
        )
        _insert(
            db,
            "api_tokens",
            id=name,
            user_id=uid,
            name=name,
            token_hash=name,
            scopes="[]",
            created_at=_ago(120),
            expires_at=expires,
            revoked_at=revoked,
        )
    _insert(
        db,
        "api_tokens",
        id="forever",
        user_id=uid,
        name="forever",
        token_hash="forever",
        scopes="[]",
        created_at=_ago(900),
    )
    audit = _ids(db, "audit_log")

    dry = _run(db, dry_run=True)
    assert _counts(dry, "ended_sessions") == {"pruned": 2}
    assert len(_ids(db, "sessions", "id_hash")) == 4

    report = _run(db)
    assert _counts(report, "login_attempts") == {"pruned": 1}
    assert _counts(report, "ended_sessions") == {"pruned": 2}
    assert _counts(report, "expired_api_tokens") == {"pruned": 1}
    assert _ids(db, "login_attempts", "email") == {"new"}
    assert _ids(db, "sessions", "id_hash") == {"revoked-new", "live"}
    # a revoked token that has not expired stays: after a restore from an
    # older backup, its row revokes the token again
    assert _ids(db, "api_tokens") == {"revoked-old", "revoked-new", "live", "forever"}
    assert audit <= _ids(db, "audit_log")


def test_sign_in_records_cover_the_new_device_notice():
    from stonks.auth.notices import NEW_DEVICE_DAYS

    with pytest.raises(ValueError):
        RetentionSettings(sign_in_days=NEW_DEVICE_DAYS - 1)


# ---- engine telemetry --------------------------------------------------------------


def test_old_engine_telemetry_is_pruned(db):
    # REQ-ADV-IMON-11: latency samples live in the status row's snapshot
    for days in (400, 10):
        at = _ago(days)
        _insert(
            db,
            "intraday_snapshots",
            portfolio_id="pf",
            day=at[:10],
            at=at,
            start_value=1.0,
            value=1.0,
            created_at=at,
        )
        _insert(
            db,
            "engine_status",
            engine_id=f"e{days}",
            calendar="XNYS",
            state="stopped",
            started_at=_ago(500),
            updated_at=at,
            snapshot_json='{"latency": {}}',
        )
    assert _counts(_run(db, engine_telemetry_days=500), "engine_status") == {"pruned": 0}
    report = _run(db)
    assert _counts(report, "intraday_snapshots") == {"pruned": 1}
    assert _counts(report, "engine_status") == {"pruned": 1}
    assert _ids(db, "engine_status", "engine_id") == {"e10"}
    assert _ids(db, "intraday_snapshots", "at") == {_ago(10)}


def test_the_row_pruner_refuses_the_audit_log_and_the_bars(db):
    from stonks.retention.state_rows import prune_state_rows

    ctx = RetentionContext(settings=RetentionSettings(), now=NOW)
    for table in ("audit_log", "bars"):
        with pytest.raises(ValueError):
            prune_state_rows(ctx, table, "created_at < ?", _ago(1))


# ---- lake rows -------------------------------------------------------------------------


def _quarantine(lake, at: datetime) -> None:
    lake.con.execute(
        "INSERT INTO quarantined_bars (ticker, timestamp, interval, close, reasons,"
        " quarantined_at) VALUES ('A.US', ?, '1d', 1.0, 'spike', ?)",
        [at, at],
    )


def test_quarantined_bars_and_ingest_runs_older_than_two_years_are_pruned(db, lake):
    naive = NOW.replace(tzinfo=None)
    _quarantine(lake, naive - timedelta(days=800))
    _quarantine(lake, naive - timedelta(days=10))
    for started, finished in (
        (naive - timedelta(days=800), naive - timedelta(days=800)),
        (naive - timedelta(days=800), None),  # still running: kept
        (naive - timedelta(days=5), naive - timedelta(days=5)),
    ):
        lake.con.execute(
            "INSERT INTO ingest_runs (source, kind, started_at, finished_at, status)"
            " VALUES ('fake', 'prices', ?, ?, 'ok')",
            [started, finished],
        )
    bars = pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "timestamp": naive - timedelta(days=3000),
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "adj_close": 1.0,
                "volume": 1,
            }
        ]
    )
    lake.upsert_bars(bars, Interval.DAY_1)
    report = _run(db, lake=lake)
    assert _counts(report, "quarantined_bars") == {"pruned": 1}
    assert _counts(report, "ingest_runs") == {"pruned": 1}
    assert lake.count_rows("quarantined_bars") == 1
    assert lake.count_rows("ingest_runs") == 2
    # the owner's bars are never pruned, however old
    assert len(lake.get_bars("A.US", Interval.DAY_1, "1990-01-01", "2030-01-01")) == 1


def _option_quote(lake, day) -> None:
    lake.con.execute(
        "INSERT INTO option_quotes (contract_id, as_of, source, underlying, bid, ask)"
        " VALUES (?, ?, 'synthetic', 'A.US', 1.0, 1.1)",
        [f"A.US:2030-01-18:C:{day.isoformat()}", day],
    )


def test_option_quotes_are_kept_until_a_retention_is_configured(db, lake):
    # REQ-ADV-OPTDATA-16: off by default (research history is the owner's),
    # a configured number of days prunes older quote days.
    today = NOW.date()
    for age in (5, 400, 4000):
        _option_quote(lake, today - timedelta(days=age))
    assert _counts(_run(db, lake=lake), "option_quotes") == {"pruned": 0}
    assert lake.count_rows("option_quotes") == 3
    dry = _run(db, lake=lake, option_quote_days=365, dry_run=True)
    assert _counts(dry, "option_quotes") == {"pruned": 2}
    assert lake.count_rows("option_quotes") == 3
    report = _run(db, lake=lake, option_quote_days=365)
    assert _counts(report, "option_quotes") == {"pruned": 2}
    assert lake.count_rows("option_quotes") == 1


def test_a_lake_rule_is_skipped_without_the_lake(db):
    report = _run(db)
    outcome = next(o for o in report.outcomes if o.rule == "quarantined_bars")
    assert outcome.status == "skipped"


# ---- dormant accounts ------------------------------------------------------------------


def _set(db, uid, **cols):
    with SqliteState(db) as state:
        for col, value in cols.items():
            state.execute(f"UPDATE users SET {col} = ? WHERE id = ?", [value, uid])


def _user(db, uid):
    with SqliteState(db) as state:
        return state.sql("SELECT * FROM users WHERE id = ?", [uid])[0]


def test_a_dormant_account_is_warned_then_erased_after_30_days(db):
    uid = add_user(db, "sleepy@example.com", Role.TRADER)
    active = add_user(db, "awake@example.com", Role.TRADER)
    admin = add_user(db, "boss@example.com", Role.ADMIN)
    old = _iso(NOW - timedelta(days=800))
    _set(db, uid, last_login_at=old, created_at=old)
    _set(db, admin, last_login_at=old, created_at=old)
    _set(db, active, last_login_at=_iso(NOW - timedelta(days=30)), created_at=old)

    published: list = []
    report = _run(db, published=published)
    assert _counts(report, "dormant_accounts")["warned"] == 1
    assert _user(db, uid)["dormant_warned_at"] == _iso(NOW)
    assert [e.audience.user_ids for e in published] == [(uid,)]
    assert published[0].level == "warning"

    # within the 30 days nothing more happens
    report = _run(db, now=NOW + timedelta(days=29), published=published)
    assert _counts(report, "dormant_accounts")["erased"] == 0
    assert len(published) == 1

    report = _run(db, now=NOW + timedelta(days=31), published=published)
    assert _counts(report, "dormant_accounts")["erased"] == 1
    gone = _user(db, uid)
    assert gone["deleted_at"] is not None and gone["email"] is None
    assert _user(db, admin)["deleted_at"] is None  # admins run the install
    assert _user(db, active)["deleted_at"] is None
    with SqliteState(db) as state:
        actions = [
            r["action"]
            for r in state.sql("SELECT action FROM audit_log WHERE target_id = ?", [uid])
        ]
    assert "account.dormant_warned" in actions and "account.deleted" in actions


def test_signing_in_after_the_warning_keeps_the_account(db):
    uid = add_user(db, "sleepy@example.com", Role.TRADER)
    old = _iso(NOW - timedelta(days=800))
    _set(db, uid, last_login_at=old, created_at=old)
    _run(db)
    _set(db, uid, last_login_at=_iso(NOW + timedelta(days=5)))
    report = _run(db, now=NOW + timedelta(days=40))
    assert _counts(report, "dormant_accounts")["erased"] == 0
    assert _user(db, uid)["deleted_at"] is None


def test_dry_run_neither_warns_nor_erases(db):
    uid = add_user(db, "sleepy@example.com", Role.TRADER)
    old = _iso(NOW - timedelta(days=800))
    _set(db, uid, last_login_at=old, created_at=old)
    report = _run(db, dry_run=True)
    assert _counts(report, "dormant_accounts")["warned"] == 1
    assert _user(db, uid)["dormant_warned_at"] is None


def test_a_failing_rule_does_not_stop_the_others(db, monkeypatch):
    from stonks.retention.rules.records import AuditLogRule

    def boom(self, ctx):
        raise RuntimeError("broken")

    monkeypatch.setattr(AuditLogRule, "apply", boom)
    report = _run(db)
    assert report.failed == ["audit_log"]
    assert next(o for o in report.outcomes if o.rule == "dormant_accounts").status == "done"


# ---- the scheduled job -----------------------------------------------------------------


def test_every_backend_has_the_retention_job():
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.local import LOCAL_ACTIONS

    for registry in (API_ACTIONS, IN_PROCESS_ACTIONS, LOCAL_ACTIONS):
        assert "retention" in registry.names()


def test_the_local_job_runs_every_rule(tmp_path):
    from stonks.config import Settings
    from stonks.scheduling.jobs import JobSpec, RunContext
    from stonks.scheduling.local import LOCAL_ACTIONS
    from stonks.scheduling.triggers import Fire, IntervalTrigger

    settings = Settings(
        state={"path": tmp_path / "state.sqlite"},
        lake={"path": tmp_path / "lake.duckdb"},
        notify={"backends": []},
    )
    with SqliteState(settings.state.path) as s:
        s.migrate()
    with DuckDBLake(settings.lake.path) as lk:
        lk.migrate()
    ctx = RunContext(
        spec=JobSpec("retention", "retention", IntervalTrigger(timedelta(days=1))),
        fire=Fire(NOW, NOW.date(), "k"),
        run_id="srun_t",
        now=NOW,
        settings=settings,
        notifier=None,  # type: ignore[arg-type]
    )
    out = LOCAL_ACTIONS.get("retention")(ctx)
    assert out.status == "succeeded", out.detail
    assert out.detail["quarantined_bars"] == {"pruned": 0}
    assert "dormant_accounts" in out.detail

    off = Settings(
        state={"path": tmp_path / "state.sqlite"},
        lake={"path": tmp_path / "lake.duckdb"},
        retention={"enabled": False},
    )
    from dataclasses import replace

    assert LOCAL_ACTIONS.get("retention")(replace(ctx, settings=off)).status == "skipped"


def test_a_failed_rule_fails_the_job():
    from stonks.scheduling.jobs import retention_outcome

    out = retention_outcome(
        {"rules": [{"rule": "logs", "status": "failed"}, {"rule": "x", "status": "done"}]}
    )
    assert out.status == "failed" and out.detail["failed"] == ["logs"]


# ---- rows the state file gains every day -------------------------------------------


def test_old_use_counters_and_deadline_notes_are_pruned(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    for days in (0, 89, 91):
        _insert(db, "usage_counters", user_id=uid, kind="chat", day=_ago(days)[:10], used=1)
    for days in (119, 121):
        _insert(
            db,
            "scheduler_deadline_alerts",
            job_name="tick",
            run_key=str(days),
            alerted_at=_ago(days),
        )
    assert _counts(_run(db, dry_run=True), "usage_counters") == {"pruned": 1}
    report = _run(db)
    assert _counts(report, "usage_counters") == {"pruned": 1}
    assert _counts(report, "deadline_alerts") == {"pruned": 1}
    assert _ids(db, "usage_counters", "day") == {_ago(0)[:10], _ago(89)[:10]}
    assert _ids(db, "scheduler_deadline_alerts", "run_key") == {"119"}


def test_scores_of_names_not_picked_go_only_when_asked_and_nothing_else_does(db):
    old, new = _ago(400)[:10], _ago(5)[:10]
    for sid, day, ticker, weight in (
        ("live", old, "NOT_PICKED", 0.0),
        ("live", old, "NO_BOOK", None),
        ("live", old, "HELD", 0.1),
        ("live", old, "SOLD", 0.0),
        ("live", new, "RECENT", 0.0),
        ("retired", old, "LAST_VIEW", 0.0),
    ):
        _insert(
            db,
            "signals",
            as_of=day,
            strategy_id=sid,
            ticker=ticker,
            tick_id="t",
            score=1.0,
            model_weight=weight,
        )
    _insert(
        db,
        "signal_events",
        as_of=old,
        strategy_id="live",
        ticker="SOLD",
        kind="exit",
        tick_id="t",
        created_at=_ago(400),
    )
    assert _counts(_run(db), "unpicked_signals") == {"pruned": 0}
    assert _counts(_run(db, signal_days=365), "unpicked_signals") == {"pruned": 2}
    assert _ids(db, "signals", "ticker") == {"HELD", "SOLD", "RECENT", "LAST_VIEW"}


def test_every_table_that_grows_each_day_is_pruned_or_kept_on_purpose():
    """A new one needs a rule or a line under "What is never pruned"."""
    text = DOCS.read_text(encoding="utf-8")
    ruled = {t for rule in retention_rules() for t in rule.tables}
    for table in (
        "tick_runs",
        "portfolio_runs",
        "risk_snapshots",
        "position_attribution",
        "signals",
        "signal_events",
        "shadow_decisions",
        "shadow_portfolio_snapshots",
        "reconcile_reports",
        "price_alert_events",
        "screen_alert_events",
        "usage_counters",
        "scheduler_deadline_alerts",
        "scheduled_runs",
        "alerts",
    ):
        assert table in ruled or f"`{table}`" in text, table

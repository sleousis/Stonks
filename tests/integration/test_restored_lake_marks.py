"""REQ-DATA-GOV-7: a restored lake is marked, and lab runs, ticks and
``stonks lab verify`` name the restore. REQ-API-OPS-10: API tokens and the
audit log survive a restore and each person is told about their tokens."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from stonks.accounts import Role, UserRepository
from stonks.accounts.audit import AuditLog
from stonks.auth.credentials import hash_secret
from stonks.lab.manifest import build_manifest
from stonks.lab.verify import VerifyTarget, verify
from stonks.ops.backup import create_backup
from stonks.ops.restore import restore_backup
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _fresh, _seed

T0 = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
LATER = T0 + timedelta(days=1)


# ---- the lake's mark -----------------------------------------------------------------


@pytest.mark.parametrize("backend", ["duckdb", "parquet"])
def test_a_restore_marks_the_lake_and_a_backup_does_not(tmp_path, backend):
    src = _seed(tmp_path / "data", backend=backend)
    backup = create_backup(src, tmp_path / "backups", now=T0)
    with DuckDBLake(src.lake) as lake:
        assert lake.last_restore() is None

    dst = _fresh(tmp_path / "restored")
    restore_backup(backup, dst, now=LATER)

    with DuckDBLake(dst.lake, read_only=True) as lake:
        mark = lake.last_restore()
    assert mark is not None
    assert mark.backup_id == backup.name
    assert mark.restored_at == LATER
    assert mark.backup_at == T0


def test_a_volume_restore_marks_the_lake_too(tmp_path):
    from stonks.ops.disaster import restore_snapshot

    src = _seed(tmp_path / "snap" / "data")
    restore_snapshot(tmp_path / "snap", tmp_path / "home", now=LATER)
    with DuckDBLake(tmp_path / "home" / "lake.duckdb", read_only=True) as lake:
        mark = lake.last_restore()
    assert mark is not None
    assert mark.restored_at == LATER
    assert mark.backup_id == src.state.parent.name
    assert mark.backup_at is None


def test_the_mark_travels_with_the_file(tmp_path):
    """A staged restore is put live by moving its files."""
    src = _seed(tmp_path / "data")
    backup = create_backup(src, tmp_path / "backups", now=T0)
    dst = _fresh(tmp_path / "staged")
    restore_backup(backup, dst, now=LATER)
    moved = tmp_path / "live.duckdb"
    shutil.move(dst.lake, moved)
    with DuckDBLake(moved, read_only=True) as lake:
        mark = lake.last_restore()
    assert mark is not None
    assert json.loads(json.dumps(mark.as_dict()))["backup_id"] == backup.name


def test_a_lake_without_the_table_has_no_restore(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        assert lake.last_restore() is None


def test_a_restore_makes_the_lab_copy_the_lake_again(tmp_path):
    from stonks.lab.offload.snapshot import lake_fingerprint

    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        before = lake_fingerprint(lake)
        lake.record_restore("stonks-b", restored_at=LATER, backup_at=T0)
        assert lake_fingerprint(lake) != before


# ---- lab runs ------------------------------------------------------------------------


def _verify(manifest: dict, lake: DuckDBLake):
    target = VerifyTarget(target="r", kind="run", class_path="m:C", params={}, manifest=manifest)
    return verify(target, lake=lake, settings=None, tolerance=0.05)


def test_lab_runs_record_the_restore_and_verify_explains_drift(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        before = build_manifest(None, SimpleNamespace(lake=lake), {})
        assert before["lake_restore"] is None
        before["created_at"] = T0.isoformat()
        assert _verify(before, lake).restored_since_run is None

        lake.record_restore("stonks-b", restored_at=LATER, backup_at=T0)

        report = _verify(before, lake)
        assert report.restored_since_run == "stonks-b"
        assert report.run_on_restored_lake is None
        assert report.as_dict()["restored_since_run"] == "stonks-b"

        after = build_manifest(None, SimpleNamespace(lake=lake), {})
        assert after["lake_restore"] == {
            "backup_id": "stonks-b",
            "backup_at": T0.isoformat(),
            "restored_at": LATER.isoformat(),
        }
        after["created_at"] = (LATER + timedelta(hours=1)).isoformat()
        report = _verify(after, lake)
        assert report.restored_since_run is None
        assert report.run_on_restored_lake == "stonks-b"


# ---- ticks ---------------------------------------------------------------------------


def test_a_tick_on_a_restored_lake_says_so(tmp_path):
    from stonks.app.ticks import scope_summary
    from stonks.production.tick import TickSettings, _run_facts

    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        settings = TickSettings(universe=["A.US"])
        assert "lake_restore" not in _run_facts(settings, False, lake)
        lake.record_restore("stonks-b", restored_at=LATER, backup_at=T0)
        facts = _run_facts(settings, False, lake)
    assert facts["lake_restore"]["backup_id"] == "stonks-b"
    # every reader of the tick sees it, not only the books' owners
    assert scope_summary({**facts, "portfolio_id": "x"}, set())["lake_restore"]


# ---- API tokens (REQ-API-OPS-10) -------------------------------------------------------


def _person(state: SqliteState, name: str) -> str:
    return (
        UserRepository(state)
        .create(
            display_name=name, role=Role.TRADER, actor="service:test", email=f"{name}@example.com"
        )
        .id
    )


def _token(
    state: SqliteState, token_id: str, user_id: str, *, expires: datetime | None = None
) -> None:
    state.execute(
        "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at, expires_at)"
        " VALUES (?, ?, ?, ?, '[\"read\"]', ?, ?)",
        [
            token_id,
            user_id,
            token_id,
            hash_secret(token_id),
            T0.isoformat(),
            expires.isoformat() if expires else None,
        ],
    )


def _notices(state: SqliteState) -> dict[str, str]:
    rows = state.sql("SELECT user_id, message FROM alerts WHERE title LIKE '%restored%'")
    return {r["user_id"]: r["message"] for r in rows}


def test_tokens_and_the_audit_log_survive_and_people_are_told(tmp_path):
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        ann, bob = _person(state, "ann"), _person(state, "bob")
        _token(state, "nightly", ann, expires=LATER + timedelta(days=30))
        _token(state, "leaked", ann)
        _token(state, "expired", ann, expires=T0)
        AuditLog(state).record("user:x", "test.mark", "thing", "1")
    backup = create_backup(src, tmp_path / "backups", now=T0)
    with SqliteState(src.state) as state:
        state.execute(
            "UPDATE api_tokens SET revoked_at = ? WHERE id = 'leaked'",
            [(T0 + timedelta(hours=1)).isoformat()],
        )
        _token(state, "brand-new", ann)

    result = restore_backup(backup, src, force=True, now=LATER)

    with SqliteState(src.state) as state:
        rows = {r["id"]: dict(r) for r in state.sql("SELECT * FROM api_tokens")}
        notices = _notices(state)
        kept = state.sql("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'test.mark'")
    assert kept[0]["n"] == 1
    assert rows["nightly"]["token_hash"] == hash_secret("nightly")
    assert rows["nightly"]["revoked_at"] is None
    # a token revoked after the backup must not come back to life
    assert rows["leaked"]["revoked_at"] is not None
    assert "brand-new" not in rows
    assert result.secured.tokens_working == 1
    assert result.secured.tokens_revoked == 1
    assert result.secured.people_told == len(notices)

    assert "Still working: nightly." in notices[ann]
    assert "No longer working: brand-new." in notices[ann]
    assert "leaked" not in notices[ann]
    assert "expired" not in notices[ann]
    assert "You had no API tokens" in notices[bob]


def test_without_the_replaced_data_the_notice_gives_the_backup_time(tmp_path):
    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        ann = _person(state, "ann")
        for i in range(5):
            _token(state, f"t{i}", ann)
    backup = create_backup(src, tmp_path / "backups", now=T0)
    dst = _fresh(tmp_path / "restored")
    restore_backup(backup, dst, now=LATER)
    with SqliteState(dst.state) as state:
        text = _notices(state)[ann]
    assert "Still working: t0, t1, t2 and 2 more." in text
    assert "made after 2026-12-10 05:00 UTC no longer works" in text


def test_a_failing_notice_never_fails_the_restore(tmp_path, monkeypatch):
    from stonks.ops import restored_tokens

    def boom(*args, **kwargs):
        raise RuntimeError("no")

    src = _seed(tmp_path / "data")
    with SqliteState(src.state) as state:
        _person(state, "ann")
    backup = create_backup(src, tmp_path / "backups", now=T0)
    monkeypatch.setattr(restored_tokens, "_publish", boom)
    result = restore_backup(backup, _fresh(tmp_path / "restored"), now=LATER)
    assert result.secured.people_told == 0


def test_the_longest_notice_fits_a_notification():
    """The event text is capped at 240 characters: nothing may be cut."""
    from stonks.notify.events import BODY_MAX
    from stonks.ops.restored_tokens import notice_text

    names = ["n" * 80] * 120
    for later_unknown in (False, True):
        for lost in ([], names):
            text = notice_text(names, lost, backup_at=T0, later_unknown=later_unknown)
            assert len(text) <= BODY_MAX

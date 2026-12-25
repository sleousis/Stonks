"""Who made a strategy and with what code (REQ-STRAT-REG-16, REQ-STRAT-REG-17),
and a periodic review logged as an intervention (REQ-STRAT-MON-5)."""

from __future__ import annotations

import json
import sqlite3
import sys
import types

import pytest

from stonks.registry import provenance
from stonks.registry.provenance import code_identity, creator_for
from stonks.registry.store import GovernanceError, StrategyRegistry, log_intervention
from stonks.store.state import SqliteState
from stonks.strategies.examples.momentum import Momentum


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


@pytest.fixture
def registry(state, tmp_path):
    return StrategyRegistry(state, tmp_path / "artifacts")


@pytest.fixture(autouse=True)
def _pinned_code(monkeypatch):
    monkeypatch.setattr(
        provenance, "_running_code", lambda: {"git_sha": "abc123", "source_hash": "src456"}
    )


def test_creator_defaults_from_the_actor():
    assert creator_for("user:usr_1") == "usr_1"
    assert creator_for("lab") == "lab"
    assert creator_for(None) == "system"
    assert creator_for("cli:me") == "system"


def test_register_records_the_creator_and_the_list_filters_by_it(registry):
    mine = registry.register(Momentum({}), reports=[], created_by="usr_a")
    starter = registry.register(Momentum({}), reports=[], created_by="starter")
    lab = registry.register(Momentum({}), reports=[], actor="lab", reason="registered by lab run r")
    shell = registry.register(Momentum({}), reports=[])
    by_id = {h.id: h.created_by for h in registry.list_all()}
    assert by_id == {mine: "usr_a", starter: "starter", lab: "lab", shell: "system"}
    assert [h.id for h in registry.list_all(created_by="usr_a")] == [mine]
    assert [h.id for h in registry.list_all("shadow", created_by="starter")] == [starter]
    assert registry.list_all("active", created_by="usr_a") == []


def test_a_source_becomes_its_person_once_and_a_person_never_changes(registry, state):
    sid = registry.register(Momentum({}), reports=[], created_by="studio")
    assert registry.set_creator(sid, "usr_a") is True
    assert registry.set_creator(sid, "usr_b") is False
    assert registry.list_all()[0].created_by == "usr_a"
    starter = registry.register(Momentum({}), reports=[], created_by="starter")
    assert registry.set_creator(starter, "usr_a") is False
    with pytest.raises(sqlite3.IntegrityError, match="keeps the person"):
        state.execute("UPDATE strategies SET created_by = 'usr_z' WHERE id = ?", [sid])


def test_register_records_the_running_code_without_a_lab_manifest(registry):
    sid = registry.register(Momentum({}), reports=[])
    (handle,) = registry.list_all()
    assert handle.id == sid
    assert handle.code_identity == {
        "kind": "package",
        "git_sha": "abc123",
        "source_hash": "src456",
        "recorded_from": "registration",
    }


def test_a_lab_registration_records_the_code_of_its_run(registry):
    meta = {"manifest": {"git_sha": "run_sha", "source_hash": "run_src"}}
    registry.register(Momentum({}), reports=[], meta=meta)
    assert registry.list_all()[0].code_identity == {
        "kind": "package",
        "git_sha": "run_sha",
        "source_hash": "run_src",
        "recorded_from": "lab_run",
    }


def test_the_code_identity_is_written_once(registry, state):
    sid = registry.register(Momentum({}), reports=[])
    with pytest.raises(sqlite3.IntegrityError, match="keeps the code identity"):
        state.execute(
            "UPDATE strategies SET code_identity_json = ? WHERE id = ?",
            [json.dumps({"kind": "package", "git_sha": "other"}), sid],
        )


def test_a_code_strategy_records_the_hash_of_its_file(tmp_path, monkeypatch):
    file = tmp_path / "draft_ab12.py"
    file.write_bytes(b"class X:\r\n    pass\r\n")
    module = types.ModuleType("stonks_user_strategies.draft_ab12")
    module.__file__ = str(file)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    identity = code_identity("stonks_user_strategies.draft_ab12:X")
    import hashlib

    assert identity == {
        "kind": "user_code",
        "code_sha256": hashlib.sha256(b"class X:\n    pass\n").hexdigest(),
    }
    assert code_identity("stonks_user_strategies.gone:X") == {
        "kind": "user_code",
        "code_sha256": None,
    }


def test_a_review_is_an_intervention_that_names_its_strategy(registry, state):
    sid = registry.register(Momentum({}), reports=[])
    change = registry.record_intervention(
        "review", actor="user:usr_a", reason="Periodic review: passed", strategy_id=sid
    )
    assert change.kind == "review"
    assert [c.kind for c in registry.status_history(sid)] == ["review"]
    with pytest.raises(GovernanceError, match="names the strategy"):
        log_intervention(state, "review", actor="user:usr_a", reason="x")


def test_the_rebuilt_log_stays_append_only_and_audits_status(registry, state):
    sid = registry.register(Momentum({}), reports=[], actor="lab", reason="registered")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute("DELETE FROM status_changes")
    with pytest.raises(sqlite3.IntegrityError, match="set_status"):
        state.execute(
            "UPDATE strategies SET status = 'retired', updated_at = 'x' WHERE id = ?", [sid]
        )


def test_the_upgrade_keeps_every_logged_row_and_names_known_creators(tmp_path, monkeypatch):
    """The provenance migration rebuilds status_changes with its rows and
    ids, and fills created_by from what was on record."""
    import shutil

    import stonks.store.state as state_mod

    real = state_mod.MIGRATIONS_DIR
    old = tmp_path / "old_migrations"
    old.mkdir()
    ours = next(real.glob("*_strategy_provenance.sql")).name
    for path in real.glob("*.sql"):
        if path.name < ours:
            shutil.copy(path, old / path.name)
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", old)
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        insert = (
            "INSERT INTO strategies (id, class_path, params_json, artifact_path, status,"
            " created_at, updated_at) VALUES (?, 'm:C', '{}', ?, 'shadow', 't', 't')"
        )
        log = (
            "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor,"
            " reason, created_at) VALUES (?, ?, ?, ?, ?, ?, 't')"
        )
        for sid in ("by_person", "by_starter", "by_lab", "unknown"):
            s.execute(insert, [sid, sid])
        s.execute(log, ["by_person", "status", None, "shadow", "lab", "registered"])
        s.execute(log, ["by_person", "config", None, None, "user:usr_a", "Put on trial"])
        s.execute(log, ["by_starter", "config", None, None, "cli", "Starter strategy: simple"])
        s.execute(log, ["by_lab", "status", None, "shadow", "lab", "registered by lab run r"])
        s.con.commit()
        before = s.sql("SELECT * FROM status_changes ORDER BY id")
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", real)
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        after = s.sql("SELECT * FROM status_changes ORDER BY id")
        assert [dict(r) for r in after] == [dict(r) for r in before]
        creators = {
            r["id"]: r["created_by"] for r in s.sql("SELECT id, created_by FROM strategies")
        }
        assert creators == {
            "by_person": "usr_a",
            "by_starter": "starter",
            "by_lab": "lab",
            "unknown": None,
        }
        registry = StrategyRegistry(s, tmp_path / "artifacts")
        change = registry.record_intervention(
            "review", actor="user:usr_a", reason="watch", strategy_id="by_lab"
        )
        assert change.id == len(before) + 1

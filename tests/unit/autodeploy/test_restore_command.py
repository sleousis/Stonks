"""``stonks-deploy rollback --restore`` end to end over fakes: the typed
phrase, the history record and the audit record for the app
(REQ-OPS-CD-23)."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from stonks.autodeploy import cli
from stonks.autodeploy.contract import RESTORE_PHRASE, Migrations
from stonks.autodeploy.pipeline import DeployRequest, Done

from .fakes import ReleaseBehaviour
from .harness import NEW, OLD, Harness, make_harness


def _failed_down(tmp_path: Path) -> tuple[Harness, str]:
    h = make_harness(tmp_path)
    (tmp_path / "data").mkdir()
    con = sqlite3.connect(tmp_path / "data" / "state.sqlite")
    con.execute("CREATE TABLE t (x)")
    con.close()
    h.builder.migrations[NEW] = Migrations(state=["001_init", "068_drain"], lake=["001_init"])
    h.app.behaviours[NEW] = ReleaseBehaviour(mode="unhealthy")
    done = h.pipeline.deploy(DeployRequest(sha=NEW))
    assert isinstance(done, Done) and done.record.result == "failed_down"
    h.clock.sleep(60)
    assert done.record.backup_id
    return h, done.record.backup_id


def _restore(h: Harness, backup: str, phrase: str) -> int:
    args = argparse.Namespace(restore=backup, confirm=phrase, reason="bad migration")
    return cli._restore(h.parts, args, "owner")


def test_the_restore_is_in_the_history_and_handed_to_the_audit_log(tmp_path: Path) -> None:
    h, backup = _failed_down(tmp_path)
    assert _restore(h, backup, RESTORE_PHRASE) == 0
    assert h.app.up and h.app.sha == OLD
    [last] = h.history.recent(1)
    assert last.kind == "rollback" and last.result == "rolled_back"
    assert last.actor == "owner" and last.backup_id == backup
    assert last.sha == OLD and last.from_sha == NEW
    [audit] = h.app.audits
    assert audit.id == last.id and audit.action == "restore_rollback"
    assert audit.actor == "owner" and audit.outcome == "succeeded"
    assert audit.backup_id == backup and audit.reason == "bad migration"
    assert audit.sha == OLD and audit.from_sha == NEW
    assert not list((h.home / "audit-outbox").glob("*"))


def test_the_audit_record_waits_until_the_app_is_up(tmp_path: Path) -> None:
    """Refused without the phrase: the app stays down, the record is kept
    and the deployer delivers it once the app answers."""
    h, backup = _failed_down(tmp_path)
    assert _restore(h, backup, "yes") == 1
    assert h.app.audits == [] and not h.app.up
    assert len(list((h.home / "audit-outbox").glob("*.json"))) == 1
    agent = h.agent()
    agent.tick()
    assert h.app.audits == []
    h.app.up = True
    agent.tick()
    agent.tick()
    [audit] = h.app.audits
    assert audit.outcome == "failed" and RESTORE_PHRASE in (audit.error or "")
    assert not list((h.home / "audit-outbox").glob("*.json"))

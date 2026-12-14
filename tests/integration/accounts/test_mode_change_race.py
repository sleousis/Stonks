"""REQ-ACCT-SUB-15: two mode changes on one follow at the same time leave
one consistent mode. Each change writes one audit row that starts from the
mode the other left and carries the auto checklist result that allowed it."""

from __future__ import annotations

import json
import threading
import time

import pytest

from stonks.accounts import (
    MIN_PAPER_DAYS_FOR_AUTO,
    Mode,
    PortfolioRepository,
    Role,
    Scope,
    SubscriptionRepository,
    UserRepository,
)
from stonks.store.state import SqliteState
from tests.fixtures.paper import accept_documents, link_connection, seed_paper_days

NOW = "2026-01-02T15:00:00+00:00"


@pytest.fixture
def ready(tmp_path):
    """A paper follow on a broker book that passes the auto checklist."""
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
        s.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('s1', 'm:C', '{}', 'active', ?, ?)",
            [NOW, NOW],
        )
        alice = Scope.for_user(
            UserRepository(s).create(display_name="Alice", role=Role.TRADER, actor="t")
        )
        accept_documents(s, alice.user_id)
        pf = PortfolioRepository(s).create(alice, name="Live", kind="broker")
        link_connection(s, pf.id)
        sub = SubscriptionRepository(s).subscribe(
            alice, strategy_id="s1", portfolio_id=pf.id, mode=Mode.PAPER
        )
        seed_paper_days(s, sub.id, MIN_PAPER_DAYS_FOR_AUTO, portfolio_id=pf.id)
    return path, alice, sub.id


def _slow_checklist(monkeypatch) -> None:
    """Hold each checklist long enough that the two changes overlap."""
    real = SubscriptionRepository._auto_blockers

    def slow(self, scope, sub, mode=Mode.AUTO):
        time.sleep(0.3)
        return real(self, scope, sub, mode)

    monkeypatch.setattr(SubscriptionRepository, "_auto_blockers", slow)


def _race(path, scope, sub_id, modes) -> list[BaseException]:
    start = threading.Barrier(len(modes))
    errors: list[BaseException] = []

    def change(mode: Mode) -> None:
        with SqliteState(path) as state:
            start.wait()
            try:
                SubscriptionRepository(state).set_mode(scope, sub_id, mode, reason=mode.value)
            except BaseException as exc:  # collected for the assertion
                errors.append(exc)

    threads = [threading.Thread(target=change, args=(m,)) for m in modes]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return errors


def _audits(path, sub_id) -> list[dict]:
    with SqliteState(path) as state:
        rows = state.sql(
            "SELECT details_json FROM audit_log WHERE action = 'subscription.mode'"
            " AND target_id = ? ORDER BY id",
            [sub_id],
        )
        mode = state.sql("SELECT mode FROM subscriptions WHERE id = ?", [sub_id])[0]["mode"]
    return [json.loads(r["details_json"]) | {"_final": mode} for r in rows]


def test_two_parallel_switches_chain_and_record_their_checklist(ready, monkeypatch):
    path, alice, sub_id = ready
    _slow_checklist(monkeypatch)
    assert _race(path, alice, sub_id, [Mode.APPROVE, Mode.AUTO]) == []

    first, second = _audits(path, sub_id)
    assert first["from"] == "paper"
    # the second change starts from what the first left, never from a stale read
    assert second["from"] == first["to"]
    assert {first["to"], second["to"]} == {"approve", "auto"}
    assert second["_final"] == second["to"]
    for row in (first, second):
        assert row["checklist"] == {
            "blockers": [],
            "paper_days_completed": MIN_PAPER_DAYS_FOR_AUTO,
            "paper_days_required": MIN_PAPER_DAYS_FOR_AUTO,
        }


def test_two_parallel_identical_switches_write_one_row(ready, monkeypatch):
    path, alice, sub_id = ready
    _slow_checklist(monkeypatch)
    assert _race(path, alice, sub_id, [Mode.AUTO, Mode.AUTO]) == []
    [only] = _audits(path, sub_id)
    assert (only["from"], only["to"], only["_final"]) == ("paper", "auto", "auto")

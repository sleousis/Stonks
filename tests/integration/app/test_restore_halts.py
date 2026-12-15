"""A halt a restore opened is cleared through the halts service only by an
admin, and only once a reconcile since the restore passed
(REQ-OPS-BAK-18)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, PortfolioRepository, Role, Scope, UserRepository
from stonks.app.errors import ConflictError
from stonks.app.halts import ClearHaltRequest, HaltService
from stonks.auth import PermissionDenied
from stonks.production.restore_halts import halt_live_books, hold_until_healthy
from stonks.store.state import SqliteState


@pytest.fixture
def restored(settings, services):
    """A trader's book at broker paper, halted by a restore."""
    with SqliteState(settings.state.path) as state:
        users = UserRepository(state)
        owner = Scope.for_user(users.get(DEFAULT_OWNER_ID))
        trader = Scope.for_user(users.create(display_name="T", role=Role.TRADER, actor="t"))
        pf = PortfolioRepository(state).create(trader, name="T book").id
        state.execute(
            "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction,"
            " actor, reason, gate_report_json, created_at) VALUES (?, 'sim_paper',"
            " 'broker_paper', 'promote', 'u', 'test', '{}', ?)",
            [pf, datetime.now(UTC).isoformat(timespec="seconds")],
        )
        state.execute("UPDATE portfolios SET live_stage = 'broker_paper' WHERE id = ?", [pf])
        [halt] = halt_live_books(state, backup_id="stonks-x")
    return {"owner": owner, "trader": trader, "pf": pf, "halt_id": halt.halt_id}


def _clean_reconcile(settings, pf: str) -> None:
    taken = datetime.now(UTC) + timedelta(seconds=5)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO reconcile_reports (id, portfolio_id, kind, as_of, taken_at, status)"
            " VALUES ('rec_after', ?, 'adhoc', ?, ?, 'clean')",
            [pf, taken.date().isoformat(), taken.isoformat(timespec="seconds")],
        )


def test_the_book_owner_cannot_clear_a_restore_halt(services, restored):
    halts = HaltService(services.context)
    with pytest.raises(PermissionDenied, match="admin"):
        halts.clear(restored["trader"], restored["halt_id"], ClearHaltRequest(reason="ok"))


def test_an_admin_clears_it_only_after_a_clean_reconcile(services, settings, restored):
    halts = HaltService(services.context)
    request = ClearHaltRequest(reason="reconciled after the restore")
    with pytest.raises(ConflictError, match="no clean reconcile since the restore"):
        halts.clear(restored["owner"], restored["halt_id"], request)

    _clean_reconcile(settings, restored["pf"])
    view = halts.clear(restored["owner"], restored["halt_id"], request)
    assert view.cleared_at is not None and view.clear_reason == request.reason


def test_nobody_clears_the_halt_that_waits_for_a_health_check(services, settings, restored):
    """REQ-PORT-CC-10: it ends when a health check passes, not by hand."""
    with SqliteState(settings.state.path) as state:
        halt_id = hold_until_healthy(state, backup_id="stonks-x")
    halts = HaltService(services.context)
    with pytest.raises(ConflictError, match="health check"):
        halts.clear(restored["owner"], halt_id, ClearHaltRequest(reason="hurry"))
    assert halts.get(restored["owner"], halt_id).active

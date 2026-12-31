"""Undo for a delete (REQ-UX-SAFE-9): the row and all that went with it come
back as they were, once, for a short time, and only to the person who
deleted them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts.models import Role
from stonks.accounts.users import UserRepository
from stonks.core.clock import FakeClock
from stonks.store import undo
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


@pytest.fixture
def owner(state) -> str:
    return UserRepository(state).create(display_name="Ann", role=Role.TRADER, actor="t").id


def _seed(state, owner: str) -> None:
    at = NOW.isoformat()
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES ('wl_1', ?, 'Tech', '[\"UP.US\"]', ?, ?)",
        [owner, at, at],
    )
    state.execute(
        "INSERT INTO price_alert_rules (id, owner_id, target_kind, watchlist_id, condition, level,"
        " created_at, updated_at) VALUES ('pal_1', ?, 'watchlist', 'wl_1', 'crosses_above', 10, ?, ?)",
        [owner, at, at],
    )
    state.execute(
        "INSERT INTO price_alert_events (rule_id, owner_id, ticker, observed_at, price, detail,"
        " created_at) VALUES ('pal_1', ?, 'UP.US', ?, 11, 'above 10', ?)",
        [owner, at, at],
    )


def _all(state) -> dict[str, list[tuple]]:
    return {
        t: [tuple(r) for r in state.sql(f"SELECT * FROM {t}")]
        for t in ("watchlists", "price_alert_rules", "price_alert_events")
    }


def _delete(state, owner: str, clock) -> None:
    with state.transaction():
        undo.delete_for_undo(state, owner, "watchlist", "wl_1", table="watchlists", clock=clock)


def test_a_deleted_row_comes_back_with_everything_that_went_with_it(state, owner):
    clock = FakeClock(NOW)
    _seed(state, owner)
    before = _all(state)
    _delete(state, owner, clock)
    assert _all(state) == {"watchlists": [], "price_alert_rules": [], "price_alert_events": []}
    with state.transaction():
        undo.restore(state, owner, "watchlist", "wl_1", clock=clock)
    assert _all(state) == before
    # Once only: a second press finds nothing.
    with pytest.raises(undo.NothingToRestore):
        undo.restore(state, owner, "watchlist", "wl_1", clock=clock)


def test_the_time_for_undo_ends(state, owner):
    clock = FakeClock(NOW)
    _seed(state, owner)
    _delete(state, owner, clock)
    clock.advance(undo.UNDO_FOR + timedelta(seconds=1))
    with pytest.raises(undo.NothingToRestore):
        undo.restore(state, owner, "watchlist", "wl_1", clock=clock)
    assert _all(state)["watchlists"] == []


def test_the_next_delete_clears_copies_past_their_time(state, owner):
    clock = FakeClock(NOW)
    _seed(state, owner)
    _delete(state, owner, clock)
    clock.advance(undo.UNDO_FOR)
    _seed(state, owner)
    _delete(state, owner, clock)
    rows = state.sql("SELECT deleted_at FROM undo_deletes")
    assert [r["deleted_at"] for r in rows] == [clock.now().isoformat(timespec="seconds")]


def test_another_person_cannot_restore_it(state, owner):
    clock = FakeClock(NOW)
    other = UserRepository(state).create(display_name="Bob", role=Role.TRADER, actor="t").id
    _seed(state, owner)
    _delete(state, owner, clock)
    with pytest.raises(undo.NothingToRestore):
        undo.restore(state, other, "watchlist", "wl_1", clock=clock)


def test_a_new_item_with_its_name_is_never_overwritten(state, owner):
    clock = FakeClock(NOW)
    _seed(state, owner)
    _delete(state, owner, clock)
    at = NOW.isoformat()
    state.execute(
        "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
        " VALUES ('wl_9', ?, 'Tech', '[]', ?, ?)",
        [owner, at, at],
    )
    with pytest.raises(undo.CannotRestore), state.transaction():
        undo.restore(state, owner, "watchlist", "wl_1", clock=clock)
    assert [r[0] for r in _all(state)["watchlists"]] == ["wl_9"]


def test_the_retention_job_removes_copies_past_their_time(state, owner):
    from stonks.retention.base import RetentionContext
    from stonks.retention.rules.undo_deletes import UndoDeletesRule
    from stonks.retention.settings import RetentionSettings

    clock = FakeClock(NOW)
    _seed(state, owner)
    _delete(state, owner, clock)
    ctx = RetentionContext(settings=RetentionSettings(), now=NOW, state=state)
    assert UndoDeletesRule().apply(ctx) == {"pruned": 0}
    ctx.now = NOW + undo.UNDO_FOR
    assert UndoDeletesRule().apply(ctx) == {"pruned": 1}

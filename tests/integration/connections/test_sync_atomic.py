"""A broker sync is all or nothing (REQ-BOOKS-FAIL-2): a failure part way
through writing leaves no half batch of activities, positions or
snapshots, and the next sync writes the whole day once."""

from __future__ import annotations

import pytest

from stonks.connections.service import ConnectionService

TOKEN = "demo-token-123456"


class _Crash(RuntimeError):
    pass


def _counts(state, pf: str) -> tuple[int, int, int]:
    return (
        state.sql("SELECT COUNT(*) FROM broker_activities")[0][0],
        state.sql("SELECT COUNT(*) FROM broker_positions")[0][0],
        state.sql(
            "SELECT COUNT(*) FROM portfolio_snapshots WHERE portfolio_id = ? AND source = 'sync'",
            [pf],
        )[0][0],
    )


def test_a_sync_that_fails_midway_writes_nothing(service, alice, state, monkeypatch):
    rec = service.connect_with_keys(alice, "fake", {"token": TOKEN}, label="Demo")
    [acc] = service.accounts(alice, rec.id)
    before = service.get(alice, rec.id)

    real_write = ConnectionService._write_portfolio

    def write_then_crash(self, *args, **kwargs):
        # The snapshot, positions and activities are written, then the
        # process fails before the sync finishes.
        real_write(self, *args, **kwargs)
        raise _Crash("power cut")

    monkeypatch.setattr(ConnectionService, "_write_portfolio", write_then_crash)
    with pytest.raises(_Crash):
        service.sync(alice, rec.id)

    assert _counts(state, acc.portfolio_id) == (0, 0, 0)
    after = service.get(alice, rec.id)
    assert after.last_sync_at == before.last_sync_at
    assert after.last_sync_status == before.last_sync_status

    # The retry writes the whole day exactly once.
    monkeypatch.setattr(ConnectionService, "_write_portfolio", real_write)
    result = service.sync(alice, rec.id)
    assert result.status == "ok"
    assert result.portfolios[0].activities_new == 2
    assert _counts(state, acc.portfolio_id) == (2, 3, 1)

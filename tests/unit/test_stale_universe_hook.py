"""A tick that trades a stale stored universe logs it and tells the admins
(REQ-UNIV-SET-26)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from stonks.core.clock import FixedClock
from stonks.production.hooks import TickHookContext, registered_hooks
from stonks.production.hooks import stale_universe as hook_mod
from stonks.universes import UniverseDefinition, UniverseStore

AS_OF = date(2026, 3, 10)


@pytest.fixture
def hook(monkeypatch):
    [found] = [h for h in registered_hooks("tick") if h.name == "stale_universe"]
    sent: list = []
    monkeypatch.setattr(found, "publish", sent.append)
    found.sent = sent  # type: ignore[attr-defined]
    return found


def _ctx(lake, *, universe_id="trade", dry_run=False, as_of=AS_OF):
    return TickHookContext(
        state=None,  # type: ignore[arg-type]
        lake=lake,
        tick_id="t1",
        as_of=as_of,
        dry_run=dry_run,
        signals=None,
        portfolios={},
        settings=SimpleNamespace(universe_id=universe_id),
    )


def _refreshed(lake, when: datetime) -> None:
    store = UniverseStore(lake)
    store.save(
        UniverseDefinition(id="trade", kind="list", name="Trade", spec={"tickers": ["A.US"]})
    )
    store.mark_refreshed("trade", 1)
    lake.con.execute("UPDATE universe_definitions SET refreshed_at = ? WHERE id = 'trade'", [when])


def _at(monkeypatch, when: datetime) -> None:
    monkeypatch.setattr(hook_mod, "SYSTEM_CLOCK", FixedClock(when))


def test_a_stale_trading_universe_is_reported_and_admins_are_told(lake, hook, monkeypatch):
    _refreshed(lake, datetime(2026, 3, 5, 22, tzinfo=UTC))  # Thursday after the close
    _at(monkeypatch, datetime(2026, 3, 10, 22, tzinfo=UTC))
    out = hook.run(_ctx(lake))
    assert out is not None
    assert out["stale_universe"]["universe_id"] == "trade"
    assert out["stale_universe"]["notified"] is True
    [event] = hook.sent
    assert event.audience.kind == "admins"
    assert event.dedupe_key == "universe_stale:trade:2026-03-10"
    assert "Trade" in event.title and event.deep_link == "/universes/trade"


def test_a_fresh_universe_or_a_ticker_list_says_nothing(lake, hook, monkeypatch):
    _refreshed(lake, datetime(2026, 3, 9, 22, tzinfo=UTC))
    _at(monkeypatch, datetime(2026, 3, 10, 22, tzinfo=UTC))
    assert hook.run(_ctx(lake)) is None
    assert hook.run(_ctx(lake, universe_id=None)) is None
    assert hook.run(_ctx(lake, universe_id="unknown")) is None
    assert hook.sent == []


def test_a_dry_run_reports_but_sends_nothing(lake, hook, monkeypatch):
    _refreshed(lake, datetime(2026, 3, 1, tzinfo=UTC))
    _at(monkeypatch, datetime(2026, 3, 10, 22, tzinfo=UTC))
    out = hook.run(_ctx(lake, dry_run=True))
    assert out is not None and out["stale_universe"]["notified"] is False
    assert hook.sent == []


def test_a_failed_refresh_is_stale(lake, hook, monkeypatch):
    _refreshed(lake, datetime(2026, 3, 10, 21, 30, tzinfo=UTC))
    UniverseStore(lake).mark_refresh_failed("trade", "vendor down")
    lake.con.execute(
        "UPDATE universe_refresh_failures SET failed_at = ? WHERE universe_id = 'trade'",
        [datetime(2026, 3, 10, 21, 45, tzinfo=UTC)],
    )
    _at(monkeypatch, datetime(2026, 3, 10, 22, tzinfo=UTC))
    out = hook.run(_ctx(lake))
    assert out is not None
    assert out["stale_universe"]["reason"] == "The last refresh did not finish."


def test_a_replayed_old_day_judges_the_refresh_as_of_that_day(lake, hook, monkeypatch):
    _refreshed(lake, datetime(2026, 3, 9, 22, tzinfo=UTC))
    _at(monkeypatch, datetime(2026, 3, 9, 22, tzinfo=UTC) + timedelta(days=60))
    assert hook.run(_ctx(lake, as_of=date(2026, 3, 10))) is None


def test_a_failed_send_never_fails_the_tick(lake, hook, monkeypatch):
    def boom(_event):
        raise RuntimeError("router down")

    monkeypatch.setattr(hook, "publish", boom)
    _refreshed(lake, datetime(2026, 3, 1, tzinfo=UTC))
    _at(monkeypatch, datetime(2026, 3, 10, 22, tzinfo=UTC))
    out = hook.run(_ctx(lake))
    assert out is not None and out["stale_universe"]["notified"] is False

"""REQ-STRAT-MODEL-18: a candidate older than ``[lifecycle]
stale_candidate_days`` (default 60) without a swap or reject raises one
alert to admins."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.lifecycle.settings import ModelLifecycleSettings
from stonks.lifecycle.stale import send_stale_candidate_alerts, stale_candidates
from stonks.registry.store import StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status

FITTED = datetime(2026, 1, 2, 9, 0, tzinfo=UTC)


@pytest.fixture
def env(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    reg = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts", clock=lambda: FITTED)
    sid = reg.register(BuyAndHold({"ticker": "A.US"}), reports=[])
    versions = ModelVersionRegistry.on(reg)
    version, rel, folder = versions.next_version(sid)
    BuyAndHold({"ticker": "A.US", "allocation": 0.5}).save(folder)
    versions.add_candidate(
        sid, version, rel, train_start=date(2025, 1, 1), train_end=date(2026, 1, 1), actor="t"
    )
    yield reg, versions, state, sid, version
    state.close()


def test_the_default_age_is_sixty_days():
    assert ModelLifecycleSettings().stale_candidate_days == 60


def test_a_candidate_is_stale_only_past_the_age(env):
    _, _, state, sid, version = env
    assert stale_candidates(state, as_of=date(2026, 3, 2), days=60) == []
    (found,) = stale_candidates(state, as_of=date(2026, 3, 3), days=60)
    assert (found.strategy_id, found.version, found.age_days) == (sid, version, 60)


def test_a_retired_strategy_has_no_stale_candidate(env):
    reg, _, state, sid, _ = env
    seed_status(reg, sid, "retired")
    assert stale_candidates(state, as_of=date(2026, 6, 1), days=60) == []


def test_a_rejected_candidate_is_not_stale(env):
    _, versions, state, sid, version = env
    versions.reject(sid, version, actor="t", reason="worse fit")
    assert stale_candidates(state, as_of=date(2026, 6, 1), days=60) == []


def test_one_alert_per_stale_candidate_to_the_admins(env):
    _, _, state, sid, version = env
    sent = []
    found = send_stale_candidate_alerts(state, as_of=date(2026, 3, 3), days=60, publish=sent.append)
    assert [(c.strategy_id, c.version) for c in found] == [(sid, version)]
    (event,) = sent
    assert event.audience.kind == "admins"
    assert event.dedupe_key == f"stale_candidate:{sid}:v{version}"
    assert event.strategy_id == sid
    assert "60 days" in event.body and f"v{version}" in event.title
    assert event.deep_link.endswith("?tab=versions")


def test_the_router_sends_it_once_however_often_the_check_runs(env):
    _, _, state, sid, version = env
    for day in (date(2026, 3, 3), date(2026, 3, 4), date(2026, 3, 10)):
        send_stale_candidate_alerts(state, as_of=day, days=60)
    rows = state.sql(
        "SELECT user_id FROM notification_outbox WHERE dedupe_key = ?",
        [f"stale_candidate:{sid}:v{version}"],
    )
    # usr_owner is the install's first admin (migration default).
    assert [r["user_id"] for r in rows] == ["usr_owner"]


def test_the_tick_hook_uses_the_configured_age_and_skips_dry_runs(env):
    from dataclasses import replace

    from stonks.production.hooks import TickHookContext, registered_hooks
    from stonks.production.tick import TickSettings

    _, _, state, sid, version = env
    [hook] = [h for h in registered_hooks("tick") if h.name == "stale_candidates"]

    def ctx(dry_run: bool, days: int) -> TickHookContext:
        settings = replace(TickSettings(universe=[]), stale_candidate_days=days)
        return TickHookContext(
            state=state, lake=None, tick_id="t", as_of=date(2026, 2, 1), dry_run=dry_run,
            signals=None, portfolios={}, settings=settings,
        )  # fmt: skip

    assert hook.run(ctx(True, 10)) is None
    assert hook.run(ctx(False, 60)) is None  # 30 days old
    assert hook.run(ctx(False, 10)) == {"stale_candidates": [f"{sid}@v{version}"]}

"""REQ-STRAT-INV-7: the materiality tier and the review frequency it sets."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.config import RegistryConfig
from stonks.registry.materiality import materiality_tiers
from stonks.registry.reviews import review_states
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        s.execute(
            "INSERT INTO users (id, email, display_name, role, status, kind, created_at)"
            " VALUES ('u1', 'ada@example.com', 'Ada', 'admin', 'active', 'human', ?)",
            [NOW.isoformat()],
        )
        yield s


def _strategy(state, sid: str) -> None:
    stamp = (NOW - timedelta(days=100)).isoformat()
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'x:Y', '{}', 'active', ?, ?)",
        [sid, stamp, stamp],
    )
    state.execute(
        "INSERT INTO status_changes (strategy_id, kind, from_status, to_status, actor,"
        " reason, created_at) VALUES (?, 'status', 'shadow', 'active', 'user:u1', 'go', ?)",
        [sid, stamp],
    )


def _follow(state, sid: str, mode: str, *, stage: str = "sim_paper", enabled: int = 1) -> None:
    pid = None
    if mode != "notify":
        pid = f"pf_{sid}_{mode}_{stage}"
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, status, live_stage, created_at)"
            " VALUES (?, 'u1', ?, 'simulated', 'active', ?, ?)",
            [pid, pid, stage, NOW.isoformat()],
        )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, enabled,"
        " created_at, updated_at) VALUES (?, 'u1', ?, ?, ?, ?, ?, ?)",
        [f"sub_{sid}_{mode}_{stage}", sid, pid, mode, enabled, NOW.isoformat(), NOW.isoformat()],
    )


@pytest.fixture
def followed(state):
    for sid in ("alone", "off", "alerts", "paper", "staged_paper", "ticket", "live"):
        _strategy(state, sid)
    _follow(state, "off", "paper", enabled=0)
    _follow(state, "alerts", "notify")
    _follow(state, "paper", "paper")
    _follow(state, "staged_paper", "paper", stage="live_small")
    _follow(state, "ticket", "approve", stage="live_small")
    _follow(state, "live", "paper")
    _follow(state, "live", "auto", stage="live_scale")
    return state


def test_the_tier_follows_the_highest_subscription(followed):
    ids = ["alone", "off", "alerts", "paper", "staged_paper", "ticket", "live"]
    assert materiality_tiers(followed, ids) == {
        "alone": "research",
        "off": "research",
        "alerts": "paper",
        "paper": "paper",
        "staged_paper": "paper",
        "ticket": "real_money",
        "live": "real_money",
    }
    assert materiality_tiers(followed, []) == {}


def test_the_daily_job_reviews_by_tier_and_records_missing_hashes(followed, tmp_path, monkeypatch):
    """The ``strategy_reviews`` action (REQ-STRAT-MON-4, REQ-STRAT-REG-18)."""
    from types import SimpleNamespace

    from stonks.config import Settings
    from stonks.registry import reviews
    from stonks.registry.store import StrategyRegistry
    from stonks.scheduling.local import strategy_reviews_action
    from stonks.strategies.examples.momentum import Momentum

    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    settings.registry.artifacts_dir = tmp_path / "artifacts"
    sid = StrategyRegistry(followed, tmp_path / "artifacts").register(Momentum({}), reports=[])
    followed.execute("UPDATE strategies SET artifact_sha256 = NULL")
    seen: list = []
    monkeypatch.setattr(
        reviews, "send_review_alerts", lambda _s, _d, every: seen.append(every) or ["live"]
    )
    ctx = SimpleNamespace(settings=settings, now=NOW)
    out = strategy_reviews_action(ctx)
    assert seen == [settings.registry.review_days()]
    assert (out.status, out.detail) == ("succeeded", {"due": ["live"], "hashed": [sid]})
    assert strategy_reviews_action(ctx).detail == {"due": ["live"]}

    def broken(_self):
        raise OSError("disk")

    monkeypatch.setattr(StrategyRegistry, "record_missing_hashes", broken)
    assert strategy_reviews_action(ctx).detail == {"due": ["live"]}


def test_real_money_is_reviewed_most_often(followed):
    every = RegistryConfig().review_days()
    assert every == {"real_money": 90, "paper": 180, "research": 365}
    states = {s.strategy_id: s for s in review_states(followed, NOW.date(), every)}
    approved = (NOW - timedelta(days=100)).date()
    assert states["live"].tier == "real_money"
    assert states["live"].every_days == 90
    assert states["live"].due
    assert states["paper"].next_review_on == approved + timedelta(days=180)
    assert not states["paper"].due
    assert states["alone"].next_review_on == approved + timedelta(days=365)

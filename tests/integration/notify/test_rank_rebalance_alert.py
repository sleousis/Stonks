"""A ranking strategy's rebalance in one alert with the rank of each name
(REQ-LEAD-RANK-16): a follower with no broker gets the names to buy and to
sell and where each stands."""

from __future__ import annotations

import json
from datetime import date

import pytest

from stonks.notify.router import RebalanceNotice, rebalance_text
from stonks.production.hooks import NotifySignal, TickHookContext
from stonks.production.hooks.notifications import EnqueueNotifications
from stonks.strategies.examples.factor_strategy import FactorStrategy

DAY = date(2026, 1, 30)
NOW_ISO = "2026-01-30T22:00:00+00:00"


def _seed(state, user_id: str) -> None:
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('rank', 'm:C', '{}', 'shadow', ?, ?)",
        [NOW_ISO, NOW_ISO],
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, mode, created_at, updated_at)"
        " VALUES ('sub_1', ?, 'rank', 'notify', ?, ?)",
        [user_id, NOW_ISO, NOW_ISO],
    )
    moves = [
        ("NVDA.US", "entry", 1),
        ("AAPL.US", "entry", 4),
        ("XOM.US", "exit", 212),
        ("GONE.US", "exit", None),
        ("MSFT.US", "decrease", 9),
    ]
    for ticker, kind, rank in moves:
        state.execute(
            "INSERT INTO signals (as_of, strategy_id, ticker, tick_id, score, rank)"
            " VALUES (?, 'rank', ?, 't1', 0.5, 1)",
            [DAY.isoformat(), ticker],
        )
        reason = {"text": f"{kind} {ticker}.", "universe_rank": rank, "universe_size": 480}
        state.execute(
            "INSERT INTO signal_events (as_of, strategy_id, ticker, kind, tick_id, strength,"
            " reason_json, created_at) VALUES (?, 'rank', ?, ?, 't1', 0.1, ?, ?)",
            [DAY.isoformat(), ticker, kind, json.dumps(reason), NOW_ISO],
        )


def _ctx(state, ranks_names: bool) -> TickHookContext:
    return TickHookContext(
        state=state,
        lake=None,  # type: ignore[arg-type]
        tick_id="t1",
        as_of=DAY,
        dry_run=False,
        signals=None,
        portfolios={},
        notify_signals=(
            NotifySignal("sub_1", "u", "rank", None, (("NVDA.US", 1.0),), ranks_names),
        ),
    )


def test_one_alert_names_every_buy_and_sell_with_its_rank(state, users):
    _seed(state, users["alice"].id)
    summary = EnqueueNotifications().run(_ctx(state, True))
    assert summary == {"notifications": {"signals": 0, "rebalances": 1, "queued": 1}}
    [row] = state.sql("SELECT * FROM notification_outbox")
    assert row["category"] == "signal"
    assert row["title"].endswith("Rank: rebalance, buy 2, sell 2")
    assert row["body"].startswith(
        "Buy NVDA.US #1, AAPL.US #4. Sell XOM.US #212, GONE.US (unranked). Ranks out of 480."
    )
    assert "On trial" in row["body"]
    assert row["dedupe_key"] == "signal:rank:rebalance:2026-01-30"
    # a re-run tick sends nothing twice
    EnqueueNotifications().run(_ctx(state, True))
    assert len(state.sql("SELECT * FROM notification_outbox")) == 1


def test_a_strategy_that_does_not_rank_keeps_one_alert_per_signal(state, users):
    _seed(state, users["alice"].id)
    summary = EnqueueNotifications().run(_ctx(state, False))
    assert summary["notifications"]["rebalances"] == 0
    assert summary["notifications"]["signals"] == 3


def test_the_text_names_a_few_and_counts_the_rest():
    notice = RebalanceNotice(
        "rank", "2026-01-30", buys=tuple((f"T{i}.US", i + 1) for i in range(8)), sells=()
    )
    words, text = rebalance_text(notice)
    assert words == "buy 8"
    assert text == "Buy T0.US #1, T1.US #2, T2.US #3, T3.US #4, T4.US #5 and 3 more."
    with pytest.raises(ValueError, match="buy or to sell"):
        RebalanceNotice("rank", "2026-01-30", buys=(), sells=())


def test_the_factor_strategy_ranks_and_explains_every_name():
    assert FactorStrategy.ranks_names is True
    strategy = FactorStrategy({"universe": "A.US,B.US,C.US"})
    strategy._remember_ranks(DAY, {"A.US": 0.1, "B.US": 0.3, "C.US": 0.2})
    assert strategy.explain("B.US", DAY, None) == {"universe_rank": 1, "universe_size": 3}
    assert strategy.explain("A.US", DAY, None)["universe_rank"] == 3
    assert strategy.explain("Z.US", DAY, None)["universe_rank"] is None


def test_the_tick_marks_a_ranking_strategy_on_its_notify_signal(monkeypatch):
    from types import SimpleNamespace

    from stonks.production import tick
    from stonks.production.ranker import SignalSet

    monkeypatch.setattr(tick, "_needs_shadow_signals", lambda run: False)
    sub = SimpleNamespace(id="sub_1", user_id="u", strategy_id="rank", portfolio_id=None)
    other = SimpleNamespace(id="sub_2", user_id="u", strategy_id="mom", portfolio_id=None)
    signals = SignalSet(
        as_of=DAY,
        scores={"rank": {"A.US": 0.9}, "mom": {"B.US": 0.1}},
        instances={"rank": FactorStrategy({"universe": "A.US"}), "mom": object()},  # type: ignore[dict-item]
    )
    run = SimpleNamespace(plan=SimpleNamespace(notify=(sub, other)), signals=signals)
    out = {s.strategy_id: s.ranks_names for s in tick._notify_signals(run)}  # type: ignore[arg-type]
    assert out == {"rank": True, "mom": False}

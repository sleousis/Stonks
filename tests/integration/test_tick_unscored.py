"""A strategy that could not be scored is not a strategy with no opinion.

When scoring fails, for the whole strategy or for one held name, the tick
holds what the strategy owns and says so (REQ-STRAT-XC-1). It never reads the
failure as "nothing picked", which sells the book.
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from stonks.accounts import (
    Mode,
    PortfolioRepository,
    Role,
    Scope,
    SubscriptionRepository,
    UserRepository,
)
from stonks.accounts.default_book import ensure_default_subscription
from stonks.config import RiskPolicy, Settings
from stonks.core.protocols import SurvivalReport
from stonks.notify import Notification
from stonks.production import scoring
from stonks.production.settings_builder import build_tick_settings
from stonks.production.tick import NOTHING_TO_TRADE, TickSettings, load_tick_plan, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.momentum import Momentum
from tests.fixtures.flaky import (
    BuysUpThenBreaks,
    DropsUpTheNextDay,
    MovesToFlat,
    QuitsUp,
    RaisesOnAll,
    RaisesOnDown,
    RaisesOnDownInAWorker,
    WorkerDiesOnDown,
    WorkerDiesOnDownInAWorker,
)
from tests.fixtures.governance import seed_status
from tests.integration.test_production_tick_exits import _hold, _latest_snapshot

AS_OF = date(2026, 3, 20)
UNIVERSE = ["UP.US", "FLAT.US", "DOWN.US"]
PARAMS = {"lookback_days": 5, "threshold": 0.0, "allocation": 0.5}


@pytest.fixture
def env(tmp_path, lake_trending):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    yield lake_trending, state, registry
    state.close()


class Notices:
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def notify(self, notification: Notification) -> None:
        self.sent.append(notification)


def _register(registry, strategy, status="active", sid=None):
    sid = registry.register(
        strategy, reports=[SurvivalReport(test_id="oos", passed=True, metrics={})], strategy_id=sid
    )
    if status != "shadow":
        seed_status(registry, sid, status)
    return sid


def _settings(**kw) -> TickSettings:
    return TickSettings(universe=UNIVERSE, initial_cash=10_000.0, **kw)


def _sells(state) -> list[str]:
    return sorted(r["ticker"] for r in state.sql("SELECT ticker FROM orders WHERE side = 'sell'"))


def _positions(state, portfolio_id=None) -> dict[str, float]:
    sql = "SELECT positions_json FROM portfolio_snapshots"
    if portfolio_id is not None:
        sql += f" WHERE portfolio_id = '{portfolio_id}'"
    return json.loads(state.sql(f"{sql} ORDER BY id DESC LIMIT 1")[0]["positions_json"])


def _summary(state, tick_id) -> dict:
    return json.loads(state.sql("SELECT summary_json FROM tick_runs WHERE id = ?", [tick_id])[0][0])


# ---- the whole strategy ----------------------------------------------------------


@pytest.mark.parametrize("strategy", [RaisesOnAll, WorkerDiesOnDown])
def test_a_strategy_that_could_not_be_scored_keeps_its_positions(env, strategy):
    lake, state, registry = env
    sid = _register(registry, strategy(PARAMS))
    _hold(state, sid, {"DOWN.US": 10.0, "FLAT.US": 5.0}, cash=1_000.0)
    notices = Notices()

    result = run_tick(state, lake, registry, _settings(), as_of=AS_OF, notifier=notices)

    assert _sells(state) == []
    assert _positions(state) == {"DOWN.US": 10.0, "FLAT.US": 5.0}
    summary = _summary(state, result.tick_id)
    assert summary["reason"] == "not_scored"
    assert summary["decision"] != NOTHING_TO_TRADE
    assert summary["not_scored"] == {"strategies": [sid], "held": ["DOWN.US", "FLAT.US"]}
    [notice] = [n for n in notices.sent if n.title == "strategies not scored"]
    assert notice.level == "warning" and sid in notice.message
    # an operator alert never names holdings
    assert "DOWN.US" not in f"{notice.message} {notice.fields}"


def test_a_strategy_that_does_not_load_keeps_its_positions(env):
    lake, state, registry = env
    sid = _register(registry, Momentum(PARAMS))
    _hold(state, sid, {"DOWN.US": 10.0}, cash=1_000.0)
    state.execute("UPDATE strategies SET class_path = 'gone.module:Gone' WHERE id = ?", [sid])

    result = run_tick(state, lake, registry, _settings(), as_of=AS_OF)

    assert _sells(state) == [] and result.status == "noop"
    assert _summary(state, result.tick_id)["reason"] == "not_scored"


def test_prices_that_stopped_for_every_name_sell_nothing(env):
    """Weeks without one new price is an update that failed, not a market
    where every company left: the book is held and the operators are told."""
    lake, state, registry = env
    sid = _register(registry, Momentum(PARAMS))
    _hold(state, sid, {"UP.US": 10.0}, cash=1_000.0)
    notices = Notices()

    result = run_tick(state, lake, registry, _settings(), as_of=date(2026, 4, 20), notifier=notices)

    assert _sells(state) == []
    assert _positions(state) == {"UP.US": 10.0}
    assert _summary(state, result.tick_id)["not_scored"] == {"strategies": [sid], "held": ["UP.US"]}
    assert "strategies not scored" in [n.title for n in notices.sent]


def test_one_name_that_stopped_is_sold_while_the_others_trade(env):
    lake, state, registry = env
    sid = _register(registry, Momentum(PARAMS))
    _hold(state, sid, {"UP.US": 10.0}, cash=1_000.0)
    day = date(2026, 4, 20)
    lake.upsert_prices(
        pd.DataFrame(
            [
                {
                    "ticker": "FLAT.US",
                    "date": day,
                    "open": 50.0,
                    "high": 50.0,
                    "low": 50.0,
                    "close": 50.0,
                    "adj_close": 50.0,
                    "volume": 1_000_000,
                }
            ]
        )
    )

    run_tick(state, lake, registry, _settings(), as_of=day)

    assert _sells(state) == ["UP.US"]


def test_a_risk_rule_still_sells_what_a_failed_strategy_holds(env):
    lake, state, registry = env
    sid = _register(registry, Momentum(PARAMS))
    run_tick(state, lake, registry, _settings(), as_of=date(2026, 3, 16))
    assert set(_positions(state)) == {"UP.US"}
    # the strategy breaks while it holds UP.US
    state.execute("UPDATE strategies SET class_path = 'tests.fixtures.flaky:RaisesOnAll'")
    risk = RiskPolicy(rules={"max_holding": {"max_holding_bars": 2}})

    result = run_tick(state, lake, registry, _settings(risk=risk), as_of=AS_OF)

    assert _sells(state) == ["UP.US"]
    assert _summary(state, result.tick_id)["not_scored"] == {"strategies": [sid], "held": []}


@pytest.mark.slow
@pytest.mark.parametrize("strategy", [RaisesOnAll, WorkerDiesOnDownInAWorker])
def test_scoring_in_worker_processes_holds_the_same_way(env, strategy, monkeypatch):
    monkeypatch.setattr(scoring, "CHUNK", 2)  # one task alone needs no process
    lake, state, registry = env
    sid = _register(registry, strategy(PARAMS))
    _hold(state, sid, {"DOWN.US": 10.0}, cash=1_000.0)
    settings = _settings(scoring_workers=2, parallel_min_estimates=1)

    result = run_tick(state, lake, registry, settings, as_of=AS_OF)

    assert _sells(state) == []
    assert _summary(state, result.tick_id)["reason"] == "not_scored"


# ---- one held name ----------------------------------------------------------------


@pytest.mark.parametrize("workers", [1, pytest.param(2, marks=pytest.mark.slow)])
def test_a_held_name_that_could_not_be_scored_is_kept(env, workers, monkeypatch):
    monkeypatch.setattr(scoring, "CHUNK", 2)
    lake, state, registry = env
    strategy = RaisesOnDown if workers == 1 else RaisesOnDownInAWorker
    sid = _register(registry, strategy(PARAMS))
    _hold(state, sid, {"DOWN.US": 10.0, "FLAT.US": 5.0}, cash=1_000.0)
    settings = _settings(scoring_workers=workers, parallel_min_estimates=1)

    result = run_tick(state, lake, registry, settings, as_of=AS_OF)

    # FLAT.US was scored and not picked, so it goes. DOWN.US was not scored.
    assert _sells(state) == ["FLAT.US"]
    positions = json.loads(_latest_snapshot(state)["positions_json"])
    assert positions["DOWN.US"] == 10.0 and positions["UP.US"] > 0
    summary = _summary(state, result.tick_id)
    assert summary["winner_strategy_id"] == sid
    assert summary["not_scored"] == {"strategies": [], "held": ["DOWN.US"]}


# ---- several strategies in one portfolio ------------------------------------------


@pytest.mark.parametrize("method", ["single_winner", "equal_weight_top_n"])
def test_one_strategy_failing_does_not_sell_its_part_of_the_portfolio(env, method):
    lake, state, registry = env
    good = _register(registry, Momentum(PARAMS), sid="good")
    bad = _register(registry, RaisesOnAll(PARAMS), sid="bad")
    pid = _portfolio(state, method, good, bad)
    _seed_book(state, pid, {"DOWN.US": (10.0, bad), "FLAT.US": (5.0, good)}, cash=1_000.0)

    run_tick(
        state, lake, registry, _settings(), as_of=AS_OF, plan=load_tick_plan(state, _settings())
    )

    assert _sells(state) == ["FLAT.US"]
    positions = _positions(state, pid)
    assert positions["DOWN.US"] == 10.0 and positions["UP.US"] > 0
    [notice] = state.sql(
        "SELECT body FROM notification_outbox WHERE title LIKE '%Positions held'"  # PAPER or LIVE
    )
    assert "DOWN.US" in notice["body"]
    # it still owns the position tomorrow
    shares = state.sql(
        "SELECT strategy_id FROM position_attribution WHERE ticker = 'DOWN.US' AND as_of = ?",
        [AS_OF.isoformat()],
    )
    assert [r["strategy_id"] for r in shares] == [bad]


def _portfolio(state, method, *strategy_ids) -> str:
    """Alice's paper portfolio, which follows the strategies in equal parts."""
    owner = Scope.for_user(
        UserRepository(state).create(display_name="Alice", role=Role.TRADER, actor="t")
    )
    pid = (
        PortfolioRepository(state)
        .create(owner, name="Alice", construction={"method": method}, initial_cash=5_000.0)
        .id
    )
    for sid in strategy_ids:
        SubscriptionRepository(state).subscribe(
            owner,
            strategy_id=sid,
            mode=Mode.PAPER,
            portfolio_id=pid,
            weight=1 / len(strategy_ids),
        )
    return pid


def _run_days(env, settings, first, last, *, follows=True) -> list[dict]:
    """One run per session from ``first`` to ``last``, and their summaries.
    Without ``follows`` it is the one book that trades every active strategy."""
    lake, state, registry = env
    out = []
    for day in pd.bdate_range(first, last):
        plan = load_tick_plan(state, settings) if follows else None
        result = run_tick(state, lake, registry, settings, as_of=day.date(), plan=plan)
        out.append(_summary(state, result.tick_id))
    return out


def _owners(state, ticker, as_of) -> dict[str, float]:
    rows = state.sql(
        "SELECT strategy_id, weight_share FROM position_attribution WHERE ticker = ? AND as_of = ?",
        [ticker, as_of],
    )
    return {r["strategy_id"]: r["weight_share"] for r in rows}


@pytest.mark.parametrize("followed", [True, False])
def test_a_broken_strategy_does_not_keep_the_others_from_selling(env, followed):
    """The shipped settings: one strategy decides alone, and a paper order
    fills at the next open, after the run that decided it."""
    _, state, registry = env
    for strategy in (QuitsUp, RaisesOnAll):
        sid = _register(registry, strategy(PARAMS), sid=strategy.id)
        if followed:
            ensure_default_subscription(state, sid)

    settings = build_tick_settings(Settings(), UNIVERSE)
    summaries = _run_days(env, settings, "2026-03-17", AS_OF, follows=followed)

    assert _sells(state) == ["UP.US"]
    assert _positions(state) == {}
    # what the broken strategy never owned is not said to be held for it
    assert "Positions held" not in str(
        [tuple(r) for r in state.sql("SELECT * FROM notification_outbox")]
    )
    assert all(not s.get("not_scored", {}).get("held") for s in summaries)


@pytest.mark.parametrize("method", ["single_winner", "equal_weight_top_n"])
def test_a_position_belongs_to_the_strategy_that_bought_it_last(env, method):
    """Another strategy held the name last week. The one that bought it
    yesterday broke, so the name is held for that one."""
    _, state, registry = env
    sids = [_register(registry, s(PARAMS), sid=s.id) for s in (MovesToFlat, BuysUpThenBreaks)]
    pid = _portfolio(state, method, *sids)
    settings = _settings(paper_fills="next_open")

    _run_days(env, settings, "2026-03-12", "2026-03-17")
    assert _owners(state, "UP.US", "2026-03-13") == {"moves_to_flat": 1.0}
    before = len(_sells(state))
    _run_days(env, settings, "2026-03-18", AS_OF)

    assert _positions(state, pid)["UP.US"] > 0
    assert "UP.US" not in _sells(state)[before:]
    # the run wrote down the new owner, so it is still protected tomorrow
    assert _owners(state, "UP.US", "2026-03-20") == {"buys_up_then_breaks": 1.0}


def test_a_position_two_strategies_bought_is_held_while_one_is_broken(env):
    _, state, registry = env
    sids = [_register(registry, s(PARAMS), sid=s.id) for s in (DropsUpTheNextDay, BuysUpThenBreaks)]
    pid = _portfolio(state, "equal_weight_top_n", *sids)

    _run_days(env, _settings(paper_fills="next_open"), "2026-03-17", AS_OF)

    assert _sells(state) == [] and _positions(state, pid)["UP.US"] > 0
    assert set(_owners(state, "UP.US", AS_OF.isoformat())) == set(sids)


def _seed_book(state, portfolio_id, held, cash):
    """A portfolio that holds ``ticker -> (quantity, strategy)`` since the day before."""
    day = "2026-03-19"
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')")
    for ticker, (qty, sid) in held.items():
        state.execute(
            "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity,"
            " order_type, status, portfolio_id, created_at, updated_at)"
            " VALUES (?, 't0', ?, ?, 'buy', ?, 'market', 'filled', ?, ?, ?)",
            [f"{day}:{sid}:{ticker}:buy", sid, ticker, qty, portfolio_id, day, day],
        )
        state.execute(
            "INSERT INTO position_attribution (tick_id, portfolio_id, as_of, ticker, strategy_id,"
            " quantity, weight_share, source, created_at)"
            " VALUES ('t0', ?, ?, ?, ?, ?, 1.0, 'decision', 'x')",
            [portfolio_id, day, ticker, sid, qty],
        )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, portfolio_id, as_of, taken_at, cash,"
        " positions_json, total_value) VALUES ('t0', ?, ?, ?, ?, ?, 0)",
        [
            portfolio_id,
            day,
            f"{day}T22:45:00+00:00",
            cash,
            json.dumps({t: q for t, (q, _) in held.items()}),
        ],
    )


# ---- test books and signals -------------------------------------------------------


def _seed_test_book(state, sid, positions, cash=1_000.0):
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')")
    state.execute(
        "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at, cash,"
        " positions_json, total_value) VALUES ('t0', ?, '2026-03-19', 'x', ?, ?, 0)",
        [sid, cash, json.dumps(positions)],
    )


def test_a_test_book_whose_strategy_failed_decides_nothing(env):
    lake, state, registry = env
    sid = _register(registry, RaisesOnAll(PARAMS), "shadow")
    _seed_test_book(state, sid, {"DOWN.US": 10.0})

    result = run_tick(state, lake, registry, _settings(), as_of=AS_OF)

    [book] = _summary(state, result.tick_id)["shadow"]
    assert (book["strategy_id"], book["status"]) == (sid, "failed")
    assert "broken" in book["error"]
    assert state.count_rows("shadow_decisions") == 0
    assert state.count_rows("shadow_portfolio_snapshots") == 1  # no evidence for the day


def test_a_test_book_keeps_a_name_that_could_not_be_scored(env):
    lake, state, registry = env
    sid = _register(registry, RaisesOnDown(PARAMS), "shadow")
    _seed_test_book(state, sid, {"DOWN.US": 10.0, "FLAT.US": 5.0})

    run_tick(state, lake, registry, _settings(), as_of=AS_OF)

    sold = state.sql("SELECT ticker FROM shadow_decisions WHERE side = 'sell'")
    assert [r["ticker"] for r in sold] == ["FLAT.US"]


def _events(state, day):
    rows = state.sql(
        "SELECT ticker, kind FROM signal_events WHERE as_of = ? ORDER BY ticker", [day.isoformat()]
    )
    return [(r["ticker"], r["kind"]) for r in rows]


def test_followers_are_not_told_to_sell_a_name_that_could_not_be_scored(env):
    """No test book: the signals come from the scores alone."""
    lake, state, registry = env
    _register(registry, RaisesOnDown(PARAMS), sid="s")
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')")
    for ticker in ("DOWN.US", "FLAT.US"):
        state.execute(
            "INSERT INTO signals (as_of, strategy_id, ticker, tick_id, score, rank)"
            " VALUES ('2026-03-19', 's', ?, 't0', 0.1, 1)",
            [ticker],
        )
    settings = _settings(shadow_enabled=False)

    run_tick(state, lake, registry, settings, as_of=AS_OF)
    assert _events(state, AS_OF) == [("FLAT.US", "exit"), ("UP.US", "entry")]

    # the strategy is repaired, and now it really does not pick the name
    state.execute(
        "UPDATE strategies SET class_path = 'stonks.strategies.examples.momentum:Momentum'"
    )
    later = date(2026, 3, 23)
    run_tick(state, lake, registry, settings, as_of=later)
    assert _events(state, later) == [("DOWN.US", "exit")]


def test_followers_hear_nothing_from_a_strategy_that_failed(env):
    lake, state, registry = env
    _register(registry, RaisesOnAll(PARAMS), sid="s")
    state.execute("INSERT INTO tick_runs (id, started_at, status) VALUES ('t0', 'x', 'ok')")
    state.execute(
        "INSERT INTO signals (as_of, strategy_id, ticker, tick_id, score, rank)"
        " VALUES ('2026-03-19', 's', 'DOWN.US', 't0', 0.1, 1)"
    )
    run_tick(state, lake, registry, _settings(shadow_enabled=False), as_of=AS_OF)
    assert _events(state, AS_OF) == []

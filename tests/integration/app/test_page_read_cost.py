"""What one page read asks of the stores: a list never reads the same thing
once more per row, a page's cards share one replay, and the journal reads
only the bars it shows. The answers stay the ones a row by row read gives.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

from stonks.accounts import DEFAULT_PORTFOLIO_ID, Mode, Scope, SubscriptionRepository
from stonks.app.golive import GoLiveService
from stonks.app.leaderboard import LeaderboardService
from stonks.app.subscriptions import SubscriptionService
from stonks.auth.principal import Principal
from stonks.core.protocols import SurvivalReport
from stonks.production.golive import evaluate_golive, gate_passes, load_paper_period
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold

NOW = datetime(2026, 3, 31, 12, tzinfo=UTC)
PF = DEFAULT_PORTFOLIO_ID
REPORTS = [
    SurvivalReport("oos", True, {"cagr_oos": 0.1, "sharpe_oos": 1.0}),
    SurvivalReport("mc_trades", True, {"p95_max_dd": 0.2, "p05_return": 0.01}),
]


@contextmanager
def _counted(monkeypatch, cls: type, *names: str) -> Iterator[list[str]]:
    """Every call of ``cls``'s methods ``names`` while the block runs."""
    calls: list[str] = []
    with monkeypatch.context() as patch:
        for name in names:
            real = getattr(cls, name)

            def wrapped(self, *args, _real=real, _name=name, **kwargs):
                calls.append(_name)
                return _real(self, *args, **kwargs)

            patch.setattr(cls, name, wrapped)
        yield calls


def _add_strategies(settings, first: int, last: int) -> None:
    """On-trial strategies with sixty days of a test book. Every other one
    loses money, so the go-live answers differ."""
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        tick = state.sql("SELECT id FROM tick_runs LIMIT 1")[0]["id"]
        for i in range(first, last):
            sid = f"many_{i:02d}"
            registry.register(BuyAndHold({"ticker": "UP.US"}), REPORTS, strategy_id=sid)
            value = 10_000.0
            for d in range(60):
                value *= 1.0 + (0.002 if i % 2 else -0.004) + 0.001 * (d % 3 - 1)
                day = date(2026, 1, 5) + timedelta(days=d)
                state.execute(
                    "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at,"
                    " cash, positions_json, total_value) VALUES (?, ?, ?, ?, 0, '{}', ?)",
                    [tick, sid, day.isoformat(), f"{day}T22:00:00+00:00", value],
                )


# ---- the ranking -------------------------------------------------------------------


def _ranking(services) -> LeaderboardService:
    return LeaderboardService(services.context, services.strategies)


def test_the_ranking_reads_each_strategy_once(services, settings, seeded, monkeypatch):
    def cost() -> tuple[int, int]:
        with _counted(monkeypatch, SqliteState, "sql", "execute") as queries:
            _ranking(services).leaderboard()
        with _counted(monkeypatch, SqliteState, "__init__") as opened:
            _ranking(services).leaderboard()
        return len(queries), len(opened)

    _add_strategies(settings, 0, 2)
    few, few_opened = cost()
    _add_strategies(settings, 2, 10)
    many, many_opened = cost()
    assert many_opened == few_opened  # no connection of its own per strategy
    assert (many - few) / 8 <= 20


def test_the_ranking_gives_the_verdict_of_each_golive_report(services, settings, seeded):
    settings.golive.min_days = 20
    _add_strategies(settings, 0, 6)
    golive = GoLiveService(services.context)
    rows = {r.strategy_id: r.golive_passed for r in _ranking(services).leaderboard().rows}
    assert len(rows) >= 8
    assert rows == {sid: golive.check(sid).passed for sid in rows}


def test_the_short_verdict_is_the_reports_verdict(settings, seeded):
    _add_strategies(settings, 0, 4)
    seen = set()
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        for days in (5, 5000):
            policy = settings.golive.model_copy(
                update={"min_days": days, "require_ci_excludes_zero": False}
            )
            for i in range(4):
                period = load_paper_period(state, registry, f"many_{i:02d}")
                verdict = gate_passes(period, policy)
                assert verdict == evaluate_golive(state, registry, period.handle.id, policy).passed
                seen.add(verdict)
    assert False in seen


def test_one_unreadable_strategy_leaves_the_other_verdicts(services, settings, seeded, monkeypatch):
    _add_strategies(settings, 0, 3)
    before = {r.strategy_id: r.golive_passed for r in _ranking(services).leaderboard().rows}
    real = StrategyRegistry.get_reports

    def broken(self, strategy_id):
        if strategy_id == "many_01":
            raise RuntimeError("unreadable")
        return real(self, strategy_id)

    monkeypatch.setattr(StrategyRegistry, "get_reports", broken)
    after = {r.strategy_id: r.golive_passed for r in _ranking(services).leaderboard().rows}
    assert after.pop("many_01") is None
    before.pop("many_01")
    assert after == before


# ---- the follows list --------------------------------------------------------------


def _owner(settings) -> Principal:
    with SqliteState(settings.state.path) as state:
        owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [PF])[0]["owner_id"]
    return Principal.create(
        user_id=owner,
        kind="human",
        role="admin",
        scopes=["read", "paper", "trade"],
        mfa_fresh=True,
        via="session",
    )


def _follow(settings, owner: Principal, first: int, last: int) -> None:
    with SqliteState(settings.state.path) as state:
        repo = SubscriptionRepository(state)
        for i in range(first, last):
            mode = Mode.PAPER if i % 3 else Mode.NOTIFY
            repo.subscribe(
                owner.scope,
                strategy_id=f"many_{i:02d}",
                mode=mode,
                portfolio_id=PF if mode is Mode.PAPER else None,
            )


def test_the_follows_list_does_not_check_each_follow_alone(services, settings, seeded, monkeypatch):
    owner = _owner(settings)
    follows = SubscriptionService(services.context)
    _add_strategies(settings, 0, 10)

    def cost() -> int:
        with _counted(monkeypatch, SqliteState, "sql", "execute") as queries:
            follows.list(owner)
        return len(queries)

    _follow(settings, owner, 0, 2)
    few = cost()
    _follow(settings, owner, 2, 10)
    assert (cost() - few) / 8 <= 2
    listed = follows.list(owner)
    assert len(listed) >= 10
    with SqliteState(settings.state.path) as state:
        repo = SubscriptionRepository(state)
        for view in listed:
            assert view.auto_blockers == repo.auto_blockers(owner.scope, view.id)
            assert view.paper_days_completed == repo.get(owner.scope, view.id).paper_days_completed


def test_a_check_before_a_switch_reads_the_strategy_again(settings, seeded):
    """Only a list shares what it read: the checklist of one follow sees a
    strategy that stopped a moment ago."""
    with SqliteState(settings.state.path) as state:
        repo = SubscriptionRepository(state)
        sub = state.sql("SELECT id FROM subscriptions WHERE strategy_id = 'bah_active'")[0]["id"]
        scope = Scope.service("cli")
        before = repo.auto_blockers(scope, sub)
        registry = StrategyRegistry(state, settings.registry.artifacts_dir)
        registry.set_status("bah_active", "retired", actor="t", reason="stopped for this test")
        assert len(repo.auto_blockers(scope, sub)) == len(before) + 1

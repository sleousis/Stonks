"""What one page read asks of the stores: a list never reads the same thing
once more per row, a page's cards share one replay, and the journal reads
only the bars it shows. The answers stay the ones a row by row read gives.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

from stonks.accounts import DEFAULT_PORTFOLIO_ID
from stonks.app.golive import GoLiveService
from stonks.app.leaderboard import LeaderboardService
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

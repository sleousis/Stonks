"""What one page read asks of the stores: a list never reads the same thing
once more per row, a page's cards share one replay, and the journal reads
only the bars it shows. The answers stay the ones a row by row read gives.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.accounts import DEFAULT_PORTFOLIO_ID, Mode, Scope, SubscriptionRepository
from stonks.app.golive import GoLiveService
from stonks.app.journal import JournalService
from stonks.app.leaderboard import LeaderboardService
from stonks.app.subscriptions import SubscriptionService
from stonks.auth.principal import Principal
from stonks.core.protocols import SurvivalReport
from stonks.production.golive import evaluate_golive, gate_passes, load_paper_period
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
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
    """Every call of ``cls``'s methods ``names`` this thread makes while the
    block runs."""
    calls: list[str] = []
    here = threading.get_ident()
    with monkeypatch.context() as patch:
        for name in names:
            real = getattr(cls, name)

            def wrapped(self, *args, _real=real, _name=name, **kwargs):
                if threading.get_ident() == here:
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
                sid = f"many_{i:02d}"
                period = load_paper_period(state, registry, sid)
                verdict = gate_passes(period, policy)
                assert verdict == evaluate_golive(state, registry, sid, policy).passed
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


# ---- the journal -------------------------------------------------------------------


def _trade(state, cid: str, ticker: str, side: str, price: float, day: str) -> int:
    ts = f"{day}T15:00:00+00:00"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, origin) VALUES (?, ?, ?, 10, 'market', 'filled', ?, ?, ?,"
        " 'manual')",
        [cid, ticker, side, ts, ts, PF],
    )
    cur = state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES (?, ?, 10, ?, 0, ?, ?)",
        [cid, ticker, price, ts, PF],
    )
    return int(cur.lastrowid or 0)


@pytest.fixture
def book(settings, seeded) -> int:
    """A closed trade in each of two names; the id of the first."""
    with SqliteState(settings.state.path) as state:
        first = _trade(state, "a1", "FLAT.US", "buy", 50.0, "2026-03-02")
        _trade(state, "a2", "FLAT.US", "sell", 50.2, "2026-03-10")
        _trade(state, "b1", "DOWN.US", "buy", 70.0, "2026-03-03")
        _trade(state, "b2", "DOWN.US", "sell", 66.0, "2026-03-12")
    return first


@pytest.fixture
def priced(monkeypatch) -> list[list[str]]:
    """The tickers of each read of daily bars."""
    reads: list[list[str]] = []
    many, one = DuckDBLake.daily_ranges, DuckDBLake.get_bars

    def daily_ranges(self, tickers, start, end):
        reads.append(sorted(tickers))
        return many(self, tickers, start, end)

    def get_bars(self, ticker, *args):
        reads.append([ticker])
        return one(self, ticker, *args)

    monkeypatch.setattr(DuckDBLake, "daily_ranges", daily_ranges)
    monkeypatch.setattr(DuckDBLake, "get_bars", get_bars)
    return reads


def test_a_journal_list_reads_the_bars_of_every_name_at_once(services, book, priced):
    JournalService(services.context, now=NOW).trades(PF)
    assert priced == [["DOWN.US", "FLAT.US", "UP.US"]]


def test_closed_results_need_no_bars(services, book, priced):
    journal = JournalService(services.context, now=NOW)
    assert journal.calendar(PF).days and journal.mistake_flags(PF)
    assert priced == []


def test_one_trade_reads_the_bars_of_its_own_name(services, book, priced):
    journal = JournalService(services.context, now=NOW)
    listed = [v for v in journal.trades(PF).items if v.trade_id == book]
    priced.clear()
    assert journal.trade(PF, book).legs == listed
    assert listed[0].mfe_pct is not None
    assert priced == [["FLAT.US"]]


def test_opening_trades_one_by_one_keeps_no_copy_of_the_book_each(services, book):
    from stonks.journal.ledger_cache import TRADES

    TRADES.clear()
    journal = JournalService(services.context, now=NOW)
    ids = {v.trade_id for v in journal.trades(PF).items}
    assert len(ids) > 1
    for trade_id in ids:
        journal.trade(PF, trade_id)
    assert len(TRADES._books) == 1


def test_a_corrected_bar_shows_in_the_next_read(services, settings, book):
    journal = JournalService(services.context, now=NOW)

    def best() -> float | None:
        return next(v.mfe_pct for v in journal.trades(PF).items if v.trade_id == book)

    first = best()
    assert first == best()
    lake = DuckDBLake(settings.lake.path)
    try:
        lake.con.execute(
            "UPDATE bars SET high = 60 WHERE ticker = 'FLAT.US' AND timestamp = '2026-03-04'"
        )
    finally:
        lake.close()
    assert best() == pytest.approx(0.2)


@pytest.mark.parametrize("backend", ["table", "parquet"])
def test_daily_ranges_are_the_bars_of_each_name(settings, seeded, backend):
    from stonks.core.interval import Interval

    lake = DuckDBLake(settings.lake.path)
    try:
        if backend == "parquet":
            lake.migrate_bars_to_parquet()
        start, end = date(2025, 12, 15), date(2026, 2, 3)
        got = lake.daily_ranges(["UP.US", "NONE.US", "DOWN.US"], start, end)
        assert list(dict.fromkeys(got["ticker"])) == ["DOWN.US", "UP.US"]
        for ticker, rows in got.groupby("ticker"):
            want = lake.get_bars(str(ticker), Interval.DAY_1, start, datetime(2026, 2, 3, 23, 59))
            for column in ("timestamp", "high", "low", "close"):
                assert rows[column].tolist() == want[column].tolist()
    finally:
        lake.close()


def test_a_failed_read_of_many_names_reads_each_name(settings, seeded, monkeypatch):
    import duckdb

    def broken(self, *args):
        raise duckdb.IOException("a file the index names is gone")

    lake = DuckDBLake(settings.lake.path)
    try:
        start, end = date(2026, 1, 5), date(2026, 2, 3)
        want = lake.daily_ranges(["UP.US", "DOWN.US"], start, end)
        monkeypatch.setattr(DuckDBLake, "prices_window", broken)
        got = lake.daily_ranges(["UP.US", "DOWN.US"], start, end)
        assert got.to_dict("list") == want.to_dict("list")
    finally:
        lake.close()

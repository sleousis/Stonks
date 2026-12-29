"""One consistent, bounded, single tick (lane tick-integrity).

REQ-PORT-TICK-9 one real tick at a time, REQ-PORT-CON-18 a first-time
user's empty book is a calm day, REQ-PORT-CC-9 and REQ-EXEC-X-11 a strategy
moved off active opens nothing anywhere, REQ-DATA-ING-13 the bar each
price came from and a late prices job, REQ-STRAT-XA-6 no swap inside a
tick."""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import replace
from datetime import date

import duckdb
import pytest

import tests.integration.test_tick_modes as modes
from stonks.accounts import Mode, PortfolioRepository, Scope
from stonks.accounts.portfolios import ArchiveRefused
from stonks.core.protocols import SurvivalReport
from stonks.core.types import Order
from stonks.production import tick as tick_mod
from stonks.production.demotions import demoted_in_portfolio, demoted_strategies
from stonks.production.prices_job import prices_job_note
from stonks.production.strategy_stops import gate_stopped
from stonks.production.tick import NOTHING_TO_TRADE, load_tick_plan, run_tick
from stonks.production.tick_deadline import TickTimeoutError
from stonks.production.tick_lock import TickRunningError, tick_lock
from stonks.production.tickets import list_tickets
from stonks.store.filelock import FileLock
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.integration.test_tick_portfolios import AS_OF, SETTINGS, People
from tests.integration.test_tick_portfolios import env as env


def _summary(state, tick_id):
    [row] = state.sql("SELECT status, summary_json FROM tick_runs WHERE id = ?", [tick_id])
    return row["status"], json.loads(row["summary_json"])


# ---- REQ-PORT-TICK-9: one real tick at a time per install -----------------------------


def test_a_second_real_tick_is_refused_and_names_the_running_one(env, monkeypatch):
    lake, state, registry = env
    monkeypatch.setattr("stonks.production.tick_lock.TICK_LOCK_WAIT_SECONDS", 0.0)
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status, summary_json) VALUES (?, ?, 'running', ?)",
        [
            "tick_2026-03-20_other",
            "2026-03-20T21:00:00+00:00",
            json.dumps({"owner": {"host": "cli-box", "pid": 777}}),
        ],
    )
    other = FileLock(state.path.with_name("state.sqlite.tick.lock"), timeout=0.0)
    other.acquire()  # as the CLI or the local scheduler in another process
    try:
        with pytest.raises(TickRunningError, match="tick_2026-03-20_other") as err:
            run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
        assert "777" in str(err.value)
        assert state.count_rows("tick_runs") == 1  # the refused start wrote no row
        assert state.count_rows("orders") == 0
        dry = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF, dry_run=True)
        assert dry.dry_run  # a dry run writes no orders and is not locked out
    finally:
        other.release()
    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
    assert result.status in ("ok", "noop")


def test_the_app_and_the_cli_report_a_refused_tick_as_a_conflict(env, monkeypatch):
    from stonks.app.errors import ConflictError
    from stonks.app.ticks import TickRequest, execute_tick

    lake, state, registry = env
    monkeypatch.setattr("stonks.production.tick_lock.TICK_LOCK_WAIT_SECONDS", 0.0)
    settings = _settings()
    with tick_lock(state), pytest.raises(ConflictError, match="try again when it ends"):
        execute_tick(settings, state, lake, registry, TickRequest(as_of=AS_OF, tickers=["UP.US"]))


def _settings():
    from stonks.config import Settings

    return Settings(production={"universe": ["UP.US"]})


# ---- REQ-PORT-CON-18: a first-time user's portfolio is a calm day ----------------------


def test_a_first_time_users_empty_portfolio_ends_ok_with_nothing_to_trade(env):
    lake, state, registry = env
    people = People(state)
    newbie = people.trader("New")
    people.book(newbie, "First book", {})  # no subscription yet
    plan = load_tick_plan(state, SETTINGS)
    assert plan.books == ()

    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF, plan=plan)

    status, summary = _summary(state, result.tick_id)
    assert status == "ok" and result.status == "noop"
    assert summary["decision"] == NOTHING_TO_TRADE == "nothing to trade"
    assert "error" not in summary


def test_a_book_whose_strategy_gave_no_signal_says_nothing_to_trade(env):
    lake, state, registry = env
    people = People(state)
    newbie = people.trader("New")
    pf = people.book(newbie, "Waiting", {"bh_up": 1.0})
    # its own universe leaves out the one name the strategy scores
    state.execute("UPDATE portfolios SET universe = ? WHERE id = ?", ['["FLAT.US"]', pf])
    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF,
                      plan=load_tick_plan(state, SETTINGS))  # fmt: skip
    [book] = [b for b in result.portfolios if b.portfolio_id == pf]
    assert book.status == "noop" and book.summary["decision"] == NOTHING_TO_TRADE
    [run] = state.sql("SELECT status, error FROM portfolio_runs WHERE portfolio_id = ?", [pf])
    assert run["status"] == "noop" and run["error"] is None


# ---- REQ-PORT-CC-9 / REQ-EXEC-X-11: off active opens nothing in any book ---------------


@pytest.fixture
def world(tmp_path, lake_trending):
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    w = modes.World(tmp_path, lake_trending)
    yield w
    w.state.close()
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


def _tick(world, as_of):
    plan = load_tick_plan(world.state, modes.SETTINGS, traders=world.traders)
    return run_tick(world.state, world.lake, world.registry, modes.SETTINGS, as_of=as_of, plan=plan)


def _side(world, side):
    return [o for o in world.orders(world.sim) if o["side"] == side]


def test_a_strategy_moved_back_on_trial_opens_nothing_but_its_exits_go_on(world):
    """REQ-EXEC-X-11, REQ-PORT-CC-9: the follow ran on paper while the
    strategy was approved, so it opens nothing from the next run."""
    world.registry.set_status("bh_up", "shadow", actor="service:system", reason="quit rule")
    result = _tick(world, modes.DAY1)
    assert world.orders(world.sim) == []
    assert result.status != "error"
    [held] = world.state.sql(
        "SELECT outcome, step, detail_json FROM trade_decisions WHERE portfolio_id = ? AND ticker = ?",
        [world.sim, "UP.US"],
    )
    assert "strategy_demoted" in str(dict(held))


def test_the_gate_keeps_the_exits_of_a_strategy_moved_back_on_trial():
    buy = Order(client_id="b", ticker="UP.US", side="buy", quantity=1.0, strategy_id="s")
    sell = Order(client_id="s", ticker="OLD.US", side="sell", quantity=1.0, strategy_id="s")
    other = Order(client_id="o", ticker="UP.US", side="buy", quantity=1.0, strategy_id="t")
    assert gate_stopped([buy, sell, other], {"s"}) == ([sell, other], [buy])


def test_a_strategy_never_approved_is_a_paper_trial_and_trades(world):
    # the starter set and fresh lab results: never active, so never demoted
    world.registry.register(
        BuyAndHold({"ticker": "UP.US", "allocation": 0.4}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
        strategy_id="trial",
    )
    world.subs.disable(world.alice, world.alice_paper, reason="swap")
    world.subs.subscribe(world.alice, strategy_id="trial", mode=Mode.PAPER, portfolio_id=world.sim)
    _tick(world, modes.DAY1)
    [order] = _side(world, "buy")
    assert order["strategy_id"] == "trial"


def test_a_paper_follow_started_again_after_the_move_is_a_new_trial(world):
    world.registry.set_status("bh_up", "shadow", actor="t", reason="quit rule")
    world.state.execute("UPDATE subscriptions SET created_at = '2020-01-01T00:00:00+00:00'")
    assert demoted_strategies(world.state, [world.alice_paper]) == {"bh_up"}
    assert demoted_in_portfolio(world.state, world.sim) == {"bh_up"}
    world.state.execute(
        "UPDATE subscriptions SET paper_since = '2999-01-01T00:00:00+00:00' WHERE id = ?",
        [world.alice_paper],
    )
    assert demoted_strategies(world.state, [world.alice_paper]) == set()
    _tick(world, modes.DAY1)
    assert len(_side(world, "buy")) == 1


def test_an_approved_again_strategy_trades_in_the_old_paper_follow(world):
    world.registry.set_status("bh_up", "shadow", actor="t", reason="quit rule")
    why = "the quit rule fired on a data error, now fixed"
    world.registry.set_status("bh_up", "active", actor="t", reason=why, override=True)
    assert demoted_strategies(world.state, [world.alice_paper]) == set()


def test_a_retired_strategy_opens_nothing_in_a_paper_book(world):
    world.registry.set_status("bh_up", "retired", actor="t", reason="moved off active")
    _tick(world, modes.DAY1)
    buys = [o for o in world.orders(world.sim) if o["side"] == "buy"]
    assert buys == []


@pytest.mark.parametrize("status", ["shadow", "retired"])
def test_a_strategy_moved_off_active_writes_no_opening_ticket_in_an_approve_book(world, status):
    world.state.execute("UPDATE subscriptions SET mode = 'approve' WHERE id = ?", [world.bob_auto])
    world.registry.set_status("bh_up", status, actor="t", reason="moved off active")
    _tick(world, modes.DAY1)
    tickets = list_tickets(world.state, portfolio_ids=[world.live])
    assert [t for t in tickets if t.side == "buy"] == []
    assert world.orders(world.live) == [] and world.book.orders == {}


def test_archiving_a_portfolio_waits_for_its_tickets_and_working_orders(world):
    world.state.execute("UPDATE subscriptions SET mode = 'approve' WHERE id = ?", [world.bob_auto])
    _tick(world, modes.DAY1)
    [ticket] = list_tickets(world.state, portfolio_ids=[world.live])
    repo = PortfolioRepository(world.state)
    with pytest.raises(ArchiveRefused, match="1 waiting ticket"):
        repo.set_status(world.bob, world.live, "archived")
    assert repo.get(world.bob, world.live).status == "active"

    world.state.execute(
        "UPDATE order_tickets SET status = 'rejected', decision_reason = 'not now' WHERE id = ?",
        [ticket.id],
    )
    world.state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " created_at, updated_at, portfolio_id) VALUES ('w1', 'UP.US', 'buy', 1, 'market',"
        " 'pending', 'submitted', 'x', 'x', ?)",
        [world.live],
    )
    with pytest.raises(ArchiveRefused, match="1 working order"):
        repo.set_status(world.bob, world.live, "archived")
    world.state.execute("UPDATE orders SET status = 'cancelled', state = 'cancelled'"
                        " WHERE client_id = 'w1'")  # fmt: skip
    assert repo.set_status(world.bob, world.live, "archived").status == "archived"
    assert repo.set_status(Scope.service("t"), world.sim, "paused").status == "paused"


# ---- REQ-PORT-TICK-10: no read and no book runs past its limit -------------------------


def _endless(lake) -> None:
    lake.con.execute("SELECT SUM(a.range * b.range) FROM range(100000000) a, range(100000) b"
                     ).fetchone()  # fmt: skip


def test_a_book_past_its_limit_ends_as_error_and_the_next_book_trades(env, monkeypatch):
    lake, state, registry = env
    people = People(state)
    for name in ("One", "Two"):
        people.book(people.trader(name), name, {"bh_up": 1.0})
    real, calls = tick_mod.load_prices, []

    def prices(lake, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            _endless(lake)
        return real(lake, *args, **kwargs)

    monkeypatch.setattr(tick_mod, "load_prices", prices)
    settings = replace(SETTINGS, book_timeout_seconds=3.0, shadow_enabled=False)
    plan = load_tick_plan(state, settings)
    slow, fine = [b.portfolio_id for b in plan.books]  # the first one to run is slow
    began = time.monotonic()
    result = run_tick(state, lake, registry, settings, as_of=AS_OF, plan=plan)

    assert time.monotonic() - began < 30
    by_id = {b.portfolio_id: b for b in result.portfolios}
    assert by_id[slow].status == "error"
    assert "took longer than 3 s" in by_id[slow].summary["error"]
    assert by_id[slow].summary["error_type"] == "TickTimeoutError"
    assert by_id[fine].status == "ok" and by_id[fine].fills == 1
    assert state.sql("SELECT 1 FROM orders WHERE portfolio_id = ?", [slow]) == []
    [run] = state.sql("SELECT status FROM portfolio_runs WHERE portfolio_id = ?", [slow])
    assert run["status"] == "error"


def test_a_live_book_past_its_limit_sends_no_order_and_keeps_auto_on(world, monkeypatch):
    """The stopped read was caught on the way: the check before the orders
    still ends the book, and a slow day is no broker failure."""
    real = tick_mod._live_context

    def slow_context(run, book, *args, **kwargs):
        if book.portfolio_id == world.live:
            with contextlib.suppress(duckdb.InterruptException):
                _endless(run.lake)
        return real(run, book, *args, **kwargs)

    monkeypatch.setattr(tick_mod, "_live_context", slow_context)
    settings = replace(modes.SETTINGS, book_timeout_seconds=3.0)
    plan = load_tick_plan(world.state, settings, traders=world.traders)
    result = run_tick(world.state, world.lake, world.registry, settings, as_of=modes.DAY1,
                      plan=plan)  # fmt: skip
    [live] = [b for b in result.portfolios if b.portfolio_id == world.live]
    assert live.status == "error" and live.summary["error_type"] == "TickTimeoutError"
    assert world.book.orders == {} and world.orders(world.live) == []
    [sub] = world.state.sql("SELECT mode, paused_reason FROM subscriptions WHERE id = ?",
                            [world.bob_auto])  # fmt: skip
    assert (sub["mode"], sub["paused_reason"]) == ("auto", None)
    assert "broker_outage" not in live.summary


def test_scoring_past_its_limit_ends_the_tick_before_anything_trades(env, monkeypatch):
    """A failed estimate only drops its ticker, so a stopped scoring must
    never read as "no opinion", which would sell the holdings."""
    lake, state, registry = env

    def endless(self, ticker, as_of, view):
        _endless(lake)

    monkeypatch.setattr(BuyAndHold, "estimate_return", endless)
    settings = replace(SETTINGS, signal_timeout_seconds=1.0)
    with pytest.raises(TickTimeoutError, match="scoring the strategies"):
        run_tick(state, lake, registry, settings, as_of=AS_OF)
    [row] = state.sql("SELECT status FROM tick_runs")
    assert row["status"] == "error"
    assert state.count_rows("orders") == 0


def test_trial_scoring_past_its_limit_never_sells_the_book_that_follows_it(env, monkeypatch):
    """A paper book that follows a strategy on trial ends as ``error`` when
    the trial scoring was stopped, and the other book still trades."""
    lake, state, registry = env
    people = People(state)
    trial = people.book(people.trader("Trial"), "Trial", {"bh_flat": 1.0})
    run_tick(state, lake, registry, SETTINGS, as_of=date(2026, 3, 19),
             plan=load_tick_plan(state, SETTINGS))  # fmt: skip
    assert state.count_rows("orders") == 1
    fine = people.book(people.trader("Fine"), "Fine", {"bh_up": 1.0})
    real = BuyAndHold.estimate_return

    def slow_on_trial(self, ticker, as_of, view):
        if self.params["ticker"] == "FLAT.US":
            _endless(lake)
        return real(self, ticker, as_of, view)

    monkeypatch.setattr(BuyAndHold, "estimate_return", slow_on_trial)
    settings = replace(SETTINGS, signal_timeout_seconds=3.0)
    result = run_tick(state, lake, registry, settings, as_of=AS_OF,
                      plan=load_tick_plan(state, settings))  # fmt: skip
    by_id = {b.portfolio_id: b for b in result.portfolios}
    assert by_id[trial].status == "error"
    assert by_id[trial].summary["error_type"] == "TickTimeoutError"
    assert len(state.sql("SELECT 1 FROM orders WHERE portfolio_id = ?", [trial])) == 1
    assert by_id[fine].status == "ok" and by_id[fine].fills == 1


def test_the_limits_come_from_the_production_settings():
    from stonks.config import Settings
    from stonks.production.settings_builder import build_tick_settings

    settings = Settings(production={"signal_timeout_seconds": 11, "book_timeout_seconds": 7})
    built = build_tick_settings(settings, ["UP.US"])
    assert (built.signal_timeout_seconds, built.book_timeout_seconds) == (11.0, 7.0)


# ---- REQ-DATA-ING-13: the bar each price came from, and a late prices job --------------


def _prices_run(state, status: str, as_of: date = AS_OF) -> None:
    state.execute(
        "INSERT INTO scheduled_runs (id, job_name, action, run_key, scheduled_for, as_of,"
        " status, instance_id, started_at) VALUES (?, 'ingest_prices', 'ingest_prices', ?,"
        " ?, ?, ?, 'i1', ?)",
        [f"srun_{status}_{as_of}", as_of.isoformat(), f"{as_of}T22:00:00+00:00",
         as_of.isoformat(), status, f"{as_of}T22:00:00+00:00"],
    )  # fmt: skip


def test_the_tick_records_the_session_of_each_bar_it_used(env):
    lake, state, registry = env
    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
    _, summary = _summary(state, result.tick_id)
    sessions = summary["bar_sessions"]
    assert sessions == {"2026-03-20": sorted(SETTINGS.universe)}
    assert "prices_job" not in summary  # no scheduler: no job to be late


def test_a_failed_prices_job_is_named_in_one_sentence(env):
    lake, state, registry = env
    _prices_run(state, "succeeded", date(2026, 3, 19))  # yesterday's ran fine
    _prices_run(state, "failed")
    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
    _, summary = _summary(state, result.tick_id)
    assert summary["prices_job"] == (
        "The prices job for 2026-03-20 failed before this tick,"
        " so some prices may come from an earlier session."
    )


def test_the_prices_job_note_for_each_state(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    try:
        assert prices_job_note(state, AS_OF) is None
        _prices_run(state, "succeeded", date(2026, 3, 19))
        assert "had not run" in (prices_job_note(state, AS_OF) or "")
        # before the first record kept: nothing is known, so nothing is said
        assert prices_job_note(state, date(2025, 3, 19)) is None
        _prices_run(state, "running")
        assert "still running" in (prices_job_note(state, AS_OF) or "")
        state.execute("UPDATE scheduled_runs SET status = 'succeeded' WHERE as_of = ?",
                      [AS_OF.isoformat()])  # fmt: skip
        assert prices_job_note(state, AS_OF) is None
    finally:
        state.close()


# ---- REQ-DATA-LOSS-7: stale fundamentals hold the strategies that read them -----------


def _fundamentals_run(world, finished: str) -> None:
    world.lake.con.execute(
        "INSERT INTO ingest_runs (source, kind, started_at, finished_at, status)"
        " VALUES ('eodhd', 'fundamentals', ?, ?, 'ok')",
        [finished, finished],
    )


def test_a_strategy_whose_fundamentals_stopped_updating_opens_nothing(world, monkeypatch):
    monkeypatch.setattr(tick_mod, "kinds_for_strategy", lambda *_a, **_k: ("fundamentals",))
    _fundamentals_run(world, "2020-01-02 08:00:00")
    result = _tick(world, modes.DAY1)
    assert world.orders(world.sim) == []
    assert result.status != "error"
    [held] = world.state.sql(
        "SELECT detail_json FROM trade_decisions WHERE portfolio_id = ? AND ticker = ?",
        [world.sim, "UP.US"],
    )
    assert "data_stale" in str(dict(held))


def test_fresh_fundamentals_let_the_strategy_trade(world, monkeypatch):
    monkeypatch.setattr(tick_mod, "kinds_for_strategy", lambda *_a, **_k: ("fundamentals",))
    _fundamentals_run(world, modes.DAY1.isoformat() + " 06:00:00")
    _tick(world, modes.DAY1)
    assert _side(world, "buy")


def test_switching_the_data_age_gate_off_lets_the_strategy_trade(world, monkeypatch):
    from stonks.ingest.data_dependencies import DataAgeSettings

    monkeypatch.setattr(tick_mod, "kinds_for_strategy", lambda *_a, **_k: ("fundamentals",))
    monkeypatch.setattr(
        modes, "SETTINGS", replace(modes.SETTINGS, data_age=DataAgeSettings(enabled=False))
    )
    _fundamentals_run(world, "2020-01-02 08:00:00")
    _tick(world, modes.DAY1)
    assert _side(world, "buy")

"""One consistent, bounded, single tick (lane tick-integrity).

REQ-PORT-TICK-9 one real tick at a time, REQ-PORT-CON-18 a first-time
user's empty book is a calm day, REQ-PORT-CC-9 and REQ-EXEC-X-11 a strategy
moved off active opens nothing anywhere, REQ-DATA-ING-13 the bar each
price came from and a late prices job, REQ-STRAT-XA-6 no swap inside a
tick."""

from __future__ import annotations

import json
from datetime import date

import pytest

import tests.integration.test_tick_modes as modes
from stonks.accounts import PortfolioRepository, Scope
from stonks.accounts.portfolios import ArchiveRefused
from stonks.production.prices_job import prices_job_note
from stonks.production.tick import NOTHING_TO_TRADE, load_tick_plan, run_tick
from stonks.production.tick_lock import TickRunningError, tick_lock
from stonks.production.tickets import list_tickets
from stonks.store.filelock import FileLock
from stonks.store.state import SqliteState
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


def test_a_retired_strategy_opens_nothing_in_a_paper_book(world):
    # a paper follow of a shadow strategy is a paper trial and still trades
    # (the starter set); a retired one opens nothing anywhere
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
        _prices_run(state, "running")
        assert "still running" in (prices_job_note(state, AS_OF) or "")
        state.execute("UPDATE scheduled_runs SET status = 'succeeded' WHERE as_of = ?",
                      [AS_OF.isoformat()])  # fmt: skip
        assert prices_job_note(state, AS_OF) is None
    finally:
        state.close()

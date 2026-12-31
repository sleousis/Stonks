"""The broker stops answering right after a book's orders went out: the
orders are at the broker and in the ledger, so the day keeps its value, its
stops and its records (roadmap 19.5, 19.10)."""

from __future__ import annotations

from dataclasses import replace

import pytest

import tests.integration.test_tick_modes as modes
from stonks.execution.brokers.base import BrokerUnavailableError
from stonks.production.portfolio_runs import list_runs
from stonks.production.risk import RiskPolicy
from stonks.production.rules.settings import RuleSettings
from stonks.production.tick import load_tick_plan, run_tick

DAY1, DAY2 = modes.DAY1, modes.DAY2
STOPS_ON = RiskPolicy(rules=RuleSettings.model_validate({"protective_stops": {"enabled": True}}))
SETTINGS = replace(modes.SETTINGS, risk=STOPS_ON)


@pytest.fixture
def world(tmp_path, lake_trending, monkeypatch):
    monkeypatch.setattr("stonks.production.tick._ACCOUNT_READ_WAIT_SECONDS", 0.0, raising=False)
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    w = modes.World(tmp_path, lake_trending)
    yield w
    w.state.close()
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


def tick(world, as_of, *, drops: int = 0, error: Exception | None = None):
    """One tick in which the ``drops`` reads of the account after the
    book's first one fail."""
    reads = 0

    def traders(account):
        trader = world.traders(account)
        read = trader.fetch_portfolio

        def fetch():
            nonlocal reads
            reads += 1
            if 1 < reads <= 1 + drops:
                raise error or BrokerUnavailableError("gateway down")
            return read()

        trader.fetch_portfolio = fetch
        return trader

    plan = load_tick_plan(world.state, SETTINGS, traders=traders)
    result = run_tick(world.state, world.lake, world.registry, SETTINGS, as_of=as_of, plan=plan)
    [live] = [r for r in result.portfolios if r.portfolio_id == world.live]
    return result, live


def snapshots(world) -> list[dict]:
    rows = world.state.sql(
        "SELECT as_of, cash, total_value FROM portfolio_snapshots WHERE portfolio_id = ?"
        " ORDER BY id",
        [world.live],
    )
    return [dict(r) for r in rows]


def test_a_read_that_works_the_next_time_changes_nothing(world):
    result, live = tick(world, DAY1, drops=2)
    assert (result.status, live.status, live.orders_placed) == ("ok", "ok", 1)
    [stop] = world.state.sql("SELECT ticker FROM orders WHERE protective = 1 AND portfolio_id = ?",
                             [world.live])  # fmt: skip
    assert stop["ticker"] == "UP.US"


def test_a_broker_that_stays_away_leaves_the_day_its_value_and_records(world):
    result, live = tick(world, DAY1, drops=99)
    assert (result.status, live.status, live.orders_placed) == ("partial", "partial", 1)
    assert live.summary["account_read_failed"] is True
    # an outage only skips: the book is not paused (roadmap 19.5)
    assert live.summary["broker_outage"] is True and "auto_paused" not in live.summary
    # the day is worth what the account held when the run began
    [snap] = snapshots(world)
    assert snap["as_of"] == DAY1.isoformat()
    assert snap["cash"] == snap["total_value"] > 0
    [run] = list_runs(world.state, world.live)
    assert (run.status, run.orders_placed) == ("partial", 1)
    [note] = world.state.sql(
        "SELECT user_id, title, body FROM notification_outbox"
        " WHERE dedupe_key LIKE 'account_unread:%'"
    )
    assert note["user_id"] == world.bob.user_id
    assert note["title"].endswith("The broker stopped answering")
    assert note["body"].startswith("1 order went to the broker, and then the account")

    # the next run reads the account again and goes on
    result, live = tick(world, DAY2)
    assert (result.status, live.status) == ("ok", "ok")
    assert snapshots(world)[-1]["cash"] < snap["cash"]


def test_a_fault_that_is_no_outage_still_pauses_the_book(world):
    _, live = tick(world, DAY1, drops=99, error=RuntimeError("bad answer"))
    assert live.summary["auto_paused"] == [world.bob_auto]
    assert snapshots(world)


def test_a_working_stop_stays_while_the_account_is_unread(world):
    def stops():
        return [
            (r["client_id"], r["state"])
            for r in world.state.sql(
                "SELECT client_id, state FROM orders WHERE protective = 1 AND portfolio_id = ?",
                [world.live],
            )
        ]

    tick(world, DAY1)
    before = stops()
    assert [state for _, state in before] == ["accepted"]
    tick(world, DAY2, drops=99)
    assert stops() == before


def test_the_operator_reads_which_account_was_not_read(world):
    from stonks.production.tick import _partial_notification

    result, _ = tick(world, DAY1, drops=99)
    note = _partial_notification(result, DAY1)
    assert note.message == f"the account of book {world.live} could not be read after its orders"
    assert note.fields["accounts_unread"] == [world.live]

"""Stored paper futures books and their daily job (REQ-LEAD-FUT-4): a held
contract rolls or closes at least 3 sessions before its last day, and a roll
that does not finish tells the trader the same day."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.futures.daily import hold, run_futures_books
from stonks.futures.ledger import book_row, held_symbols, open_book, open_books, unsent_alerts
from stonks.production.halts import trip_halt
from stonks.store.futures import upsert_contracts
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user
from tests.unit.futures_fixtures import contract

# ESH25 has its last trade day on Friday 2025-03-21, so Tuesday the 18th is
# the last day with 3 sessions left.
OPENED, LAST_SAFE = date(2025, 3, 10), date(2025, 3, 18)
PID = "pf_fut"


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
    uid = add_user(path, "trader@example.com")
    with SqliteState(path) as s:
        s.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
            " VALUES (?, ?, 'Paper', 'simulated', '2025-01-01T00:00:00+00:00')",
            [PID, uid],
        )
        yield s


def bars(lake, rows):
    frame = pd.DataFrame(rows, columns=["ticker", "timestamp", "close"])
    frame["timestamp"] = pd.to_datetime(frame["timestamp"])
    for col in ("open", "high", "low", "adj_close"):
        frame[col] = frame["close"]
    frame["volume"] = 0
    lake.upsert_bars(frame, Interval.parse("1d"))


@pytest.fixture
def lake(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lk:
        lk.migrate()
        upsert_contracts(lk.con, [contract("ESH25"), contract("ESM25")])
        bars(lk, [("ESH25", OPENED, 5_000.0), ("ESM25", OPENED, 5_020.0)])
        yield lk


@pytest.fixture
def held(state, lake):
    open_book(state, PID, 100_000.0, "usd")
    assert hold(state, lake, PID, "ESH25", 0.6, OPENED) == []
    assert held_symbols(state, PID) == {"ESH25": 2}
    return state


def test_the_job_marks_then_rolls_on_the_last_safe_day(held, lake):
    sent = []
    before = book_row(held, PID).cash
    bars(lake, [("ESH25", date(2025, 3, 17), 5_010.0), ("ESM25", date(2025, 3, 17), 5_030.0)])
    out = run_futures_books(held, lake, date(2025, 3, 17), sent.append)
    assert (out.books, out.rolled) == (1, 0)
    assert book_row(held, PID).cash == pytest.approx(before + 2 * 10 * 5)
    # the same day again moves nothing
    run_futures_books(held, lake, date(2025, 3, 17), sent.append)
    assert book_row(held, PID).cash == pytest.approx(before + 100)

    bars(lake, [("ESH25", LAST_SAFE, 5_010.0), ("ESM25", LAST_SAFE, 5_030.0)])
    out = run_futures_books(held, lake, LAST_SAFE, sent.append)
    assert out.rolled == 1 and sent == []
    assert list(held_symbols(held, PID)) == ["ESM25"]
    row = book_row(held, PID)
    assert row.roll_cost > 0 and row.last_day == LAST_SAFE
    kinds = held.sql("SELECT kind, symbol FROM futures_paper_fills ORDER BY id")
    assert [tuple(r) for r in kinds] == [("trade", "ESH25"), ("roll", "ESH25"), ("roll", "ESM25")]
    # a late run of an older day leaves the newer book alone
    run_futures_books(held, lake, OPENED, sent.append)
    assert book_row(held, PID) == row


def test_a_failed_roll_alerts_the_owner_the_same_day_and_is_tried_again(held, lake):
    sent = []
    out = run_futures_books(held, lake, LAST_SAFE, sent.append)  # no price that day
    assert out.failed == 1 and out.alerts_sent == 1
    assert sent[0].portfolio_id == PID and sent[0].urgency == "high"
    assert "2025-03-18" in sent[0].dedupe_key
    run_futures_books(held, lake, LAST_SAFE, sent.append)
    assert len(sent) == 1  # once a day
    bars(lake, [("ESH25", LAST_SAFE, 5_000.0)])
    out = run_futures_books(held, lake, LAST_SAFE, sent.append)
    assert out.closed == 1 and held_symbols(held, PID) == {}


def test_a_notice_that_could_not_be_sent_goes_out_with_the_next_run(held, lake):
    def down(event):
        raise RuntimeError("router down")

    assert run_futures_books(held, lake, LAST_SAFE, down).alerts_sent == 0
    assert len(unsent_alerts(held)) == 1
    sent = []
    assert run_futures_books(held, lake, LAST_SAFE, sent.append).alerts_sent == 1
    assert unsent_alerts(held) == []


@pytest.mark.parametrize(("mode", "left"), [("buys", {}), ("all", {"ESH25": 2})])
def test_a_halt_is_respected(held, lake, mode, left):
    trip_halt(
        held,
        "kill",
        portfolio_id=PID,
        halt=mode,
        reason="test",
        actor="test",
        on=LAST_SAFE,
    )
    bars(lake, [("ESH25", LAST_SAFE, 5_000.0), ("ESM25", LAST_SAFE, 5_020.0)])
    sent = []
    run_futures_books(held, lake, LAST_SAFE, sent.append)
    assert held_symbols(held, PID) == left
    assert len(sent) == (1 if left else 0)
    with pytest.raises(ValueError, match="stopped"):
        hold(held, lake, PID, "ESM25", 0.5, LAST_SAFE)


def test_a_book_that_cannot_be_worked_tells_its_owner(held, lake):
    lake.con.execute("DELETE FROM futures_contracts")
    sent = []
    out = run_futures_books(held, lake, LAST_SAFE, sent.append)
    assert out.broken == 1 and len(sent) == 1
    assert held_symbols(held, PID) == {"ESH25": 2}


def test_an_archived_portfolio_is_left_alone(held, lake):
    held.execute("UPDATE portfolios SET status = 'archived' WHERE id = ?", [PID])
    assert open_books(held) == []


def test_what_hold_refuses(held, lake):
    for symbol, weight, day, why in [
        ("NOPE", 0.5, OPENED, "no stored contract"),
        ("ESH25", 1.5, OPENED, "leverage"),
        ("ESH25", 0.5, date(2025, 3, 1), "already marked"),
        ("ESH25", 0.5, date(2025, 3, 30), "no price"),
    ]:
        with pytest.raises(ValueError, match=why):
            hold(held, lake, PID, symbol, weight, day)
    bars(lake, [("ESH25", LAST_SAFE, 5_000.0)])
    with pytest.raises(ValueError, match="later contract"):
        hold(held, lake, PID, "ESH25", 0.5, LAST_SAFE)
    hold(held, lake, PID, "ESH25", 0.0, LAST_SAFE)
    assert held_symbols(held, PID) == {}


def test_a_second_book_on_a_portfolio_is_refused(held):
    with pytest.raises(ValueError, match="already has"):
        open_book(held, PID, 1.0, "USD")

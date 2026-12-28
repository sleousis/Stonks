"""A book ends with the same shares and cash whatever night each split and
dividend reaches the lake. Random books, each run once as if every event was
known on its ex-date and once with every event up to a week late."""

from __future__ import annotations

import random
from datetime import date

import pandas as pd
import pytest

import stonks.production.corporate_actions as ca
from stonks.core.corporate_actions import CorporateActions, Dividend, Split
from stonks.core.types import Portfolio
from stonks.store.state import SqliteState

DAYS = [d.date() for d in pd.bdate_range("2026-03-02", periods=14)]
WITHHOLDING = 0.15


@pytest.fixture
def state(tmp_path, monkeypatch):
    # every session has its bar, so an event is never waiting for one
    monkeypatch.setattr(ca, "_last_bar_dates", lambda lake, ts, as_of: dict.fromkeys(ts, as_of))
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    yield s
    s.close()


def _case(rng: random.Random):
    """Two to four events of one ticker, the night each one arrives, and the
    shares traded each day after the events of that day."""
    events = []
    for i in rng.sample(range(2, 9), rng.randint(2, 4)):
        if rng.random() < 0.5:
            events.append(Split("X", DAYS[i], rng.choice([2.0, 3.0, 4.0, 0.5, 0.2])))
        else:
            events.append(Dividend("X", DAYS[i], rng.choice([0.25, 1.0])))
    arrives = [min(DAYS.index(e.ex_date) + rng.randint(0, 5), len(DAYS) - 1) for e in events]
    trades = [rng.randint(-3, 3) for _ in DAYS]
    return events, arrives, trades, rng.choice([1_000.0, -1_000.0])


def _on_time(events, trades, held: float) -> tuple[float, float]:
    cash = 0.0
    for i, day in enumerate(DAYS):
        if i:
            for e in sorted(events, key=lambda e: isinstance(e, Dividend)):
                if e.ex_date != day:
                    continue
                if isinstance(e, Split):
                    held *= e.ratio
                else:
                    cash += ca.dividend_cash(held, e.amount, WITHHOLDING)
        held += trades[i]
    return held, cash


def _as_it_arrived(state, book: str, events, arrives, trades, held: float) -> tuple[float, float]:
    snapshots: list[tuple[date, dict[str, float]]] = []
    portfolio = Portfolio(cash=0.0, positions={"X": held})
    for i, day in enumerate(DAYS):
        known = CorporateActions.from_events(
            e for e, a in zip(events, arrives, strict=True) if a <= i
        )
        plan = ca.plan_events(
            None,
            known,
            as_of=day,
            start=DAYS[0],
            handled=ca.handled_events(state, book),
            history=lambda: snapshots,
        )
        records = ca.PlanRun(portfolio, plan, withholding_rate=WITHHOLDING).finish()
        ca.record_plan(state, plan, records, portfolio_id=book, tick_id="t", as_of=day, now="x")
        portfolio.positions["X"] += trades[i]
        snapshots.append((day, dict(portfolio.positions)))
    return portfolio.positions["X"], portfolio.cash


def test_the_night_an_event_arrives_changes_nothing_in_the_end(state):
    rng = random.Random(20261225)
    for n in range(300):
        events, arrives, trades, held = _case(rng)
        with state.transaction():
            got = _as_it_arrived(state, f"book{n}", events, arrives, trades, held)
        assert got == pytest.approx(_on_time(events, trades, held)), (events, arrives, trades)


def test_the_ledger_holds_what_every_dividend_paid_in_the_end(state):
    """Tax and the reports read the cash of a dividend from its row."""
    rng = random.Random(7)
    for n in range(60):
        events, arrives, trades, held = _case(rng)
        with state.transaction():
            _, cash = _as_it_arrived(state, f"book{n}", events, arrives, trades, held)
        [row] = state.sql(
            "SELECT COALESCE(SUM(cash_delta), 0) AS cash FROM corporate_action_ledger"
            " WHERE portfolio_id = ?",
            [f"book{n}"],
        )
        assert row["cash"] == pytest.approx(cash)

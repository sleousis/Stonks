"""What a book owns, counted over a stock split.

The ledger keeps a fill in the shares of its day, and the broker counts in
today's. Here a split happened between the two, and every reader still sees
the whole position: a book the engine rebuilds or reads at a broker, the
intraday P&L at the start of a day, the check for a position with no stop,
and the check for a stop that may have filled while Stonks was off."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.core.clock import FakeClock
from stonks.core.types import Portfolio
from stonks.engine.sim_broker import IntradaySimBroker
from stonks.production.corporate_actions import load_corporate_actions
from stonks.production.intraday_pnl import (
    PORTFOLIO_BOOK,
    IntradayPnlTracker,
    MarkBook,
    lake_reference_prices,
)
from stonks.production.live.lost_stops import lost_stops
from stonks.production.live.unprotected import alert_missing_stops, unprotected_positions
from stonks.production.risk import RiskPolicy
from stonks.production.rules._stop_settings import ProtectiveStopSettings
from stonks.production.rules.settings import RuleSettings
from tests.unit.engine.engine_fixtures import (
    PARITY_FILLS,
    book,
    day_frame,
    record,
    replay_process,
)
from tests.unit.engine.minute_lake import DAYS, MinuteMomentum, minute_lake
from tests.unit.engine.test_process import _AccountBroker

PF = DEFAULT_PORTFOLIO_ID
DAY = DAYS[0]
SPLIT_DAY = date(2026, 9, 23)
TICKER = "AAA.US"
SPLITS = pytest.mark.parametrize("ratio", [10.0, 0.1], ids=["10 for 1", "1 for 10"])
STOPS_ON = RiskPolicy(rules=RuleSettings.model_validate({"protective_stops": {"enabled": True}}))


@pytest.fixture
def lake():
    lk = minute_lake()
    yield lk
    lk.close()


@pytest.fixture
def recording(tmp_path):
    return record(day_frame(DAY), tmp_path / "rec")


def split(lake, ratio, day=SPLIT_DAY, ticker=TICKER):
    lake.upsert_stock_splits(pd.DataFrame([{"ticker": ticker, "date": day, "ratio": ratio}]))


def trade(state, cid, side, qty, price, day, *, stop_of=None, state_="filled", fill=True):
    """An order of the book (a protective stop when ``stop_of`` names its
    entry) and its fill at noon of ``day``."""
    at = f"{day.isoformat()}T16:00:00+00:00"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, state,"
        " portfolio_id, protective, stop_price, decision_context_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [cid, TICKER, side, qty, "stop" if stop_of else "market",
         state_ if state_ in ("filled", "cancelled") else "pending", state_, PF,
         int(bool(stop_of)), price if stop_of else None,
         json.dumps({"entry_client_id": stop_of}) if stop_of else None, at, at],
    )  # fmt: skip
    if fill:
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES (?, ?, ?, ?, 0, ?, ?)",
            [cid, TICKER, qty, price, at, PF],
        )


def handled(state, ratio, day=SPLIT_DAY):
    """The evening run of ``day`` recorded the split for the book."""
    state.execute(
        "INSERT INTO corporate_action_ledger (portfolio_id, ticker, ex_date, kind, value,"
        " quantity_before, quantity_after, cash_delta, applied_at)"
        " VALUES (?, ?, ?, 'split', ?, 0, 0, 0, ?)",
        [PF, TICKER, day.isoformat(), ratio, f"{day.isoformat()}T22:00:00+00:00"],
    )


BEFORE = date(2026, 9, 21)


# ---- the intraday engine --------------------------------------------------------------


@SPLITS
def test_a_simulated_engine_book_is_rebuilt_in_todays_shares(lake, state, recording, ratio):
    trade(state, "old", "buy", 100.0, 600.0, BEFORE)
    split(lake, ratio)
    process = replay_process(lake, state, recording, [book(PF)])
    process.start()
    held = process.book_portfolio(book(PF).id)
    assert held.positions == {TICKER: pytest.approx(100.0 * ratio)}
    assert held.cash == pytest.approx(100_000.0 - 60_000.0)


class Watcher(MinuteMomentum):
    """Decides nothing and keeps the portfolio it was shown."""

    def decide(self, my_picks, portfolio, prices, as_of):
        self.shown = portfolio
        return []


def test_a_simulated_books_entry_price_weighs_its_new_shares(lake, state, recording):
    """100 at 600 became 1,000 at 60, and 1,000 more were bought at 66."""
    trade(state, "old", "buy", 100.0, 600.0, BEFORE)
    split(lake, 10.0, day=date(2026, 9, 22))
    trade(state, "more", "buy", 1_000.0, 66.0, SPLIT_DAY)
    watcher = Watcher({"lookback": 10})
    replay_process(lake, state, recording, [book(PF)], strategy=watcher).run()
    assert watcher.shown.positions == {TICKER: pytest.approx(2_000.0)}
    assert watcher.shown.entries[TICKER].price == pytest.approx(63.0)


@SPLITS
def test_an_engine_book_at_a_broker_owns_every_new_share(lake, state, recording, ratio):
    trade(state, "old", "buy", 100.0, 600.0, BEFORE)
    split(lake, ratio)
    held = 100.0 * ratio
    clock = FakeClock(datetime(2026, 9, 24, tzinfo=UTC))
    sim = IntradaySimBroker(
        Portfolio(cash=5_000.0, positions={TICKER: held}), fill=PARITY_FILLS, clock=clock
    )
    account = _AccountBroker(sim, {TICKER: 3.0})
    process = replay_process(lake, state, recording, [book(PF, broker=account)])
    process.start()
    # the owner's three shares stay theirs
    assert process.book_portfolio(book(PF).id).positions == {TICKER: pytest.approx(held)}


# ---- intraday P&L --------------------------------------------------------------------


def snapshot(state, quantity, cash=1_000.0, day=date(2026, 9, 22)):
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status) VALUES ('t1', ?, 'ok')", [day.isoformat()]
    )
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, taken_at, cash, positions_json, total_value,"
        " as_of, portfolio_id) VALUES ('t1', ?, ?, ?, 0, ?, ?)",
        [f"{day.isoformat()}T21:00:00+00:00", cash, json.dumps({TICKER: quantity}),
         day.isoformat(), PF],
    )  # fmt: skip


def daily(lake, closes):
    lake.upsert_prices(
        pd.DataFrame(
            [
                {"ticker": TICKER, "date": d, "open": c, "high": c, "low": c, "close": c,
                 "adj_close": c, "volume": 1_000}
                for d, c in closes.items()
            ]
        )
    )  # fmt: skip


@pytest.mark.parametrize("managed", [[], [PF]], ids=["simulated", "at a broker"])
@SPLITS
def test_the_day_of_a_split_starts_with_no_gain_and_no_loss(lake, state, ratio, managed):
    """Yesterday's 100 shares closed at 600. Today they are ten times as
    many at a tenth of the price, and one percent up."""
    trade(state, "old", "buy", 100.0, 500.0, BEFORE)
    snapshot(state, 100.0)
    daily(lake, {date(2026, 9, 22): 600.0})
    split(lake, ratio)
    at = datetime(2026, 9, 23, 14, 0, tzinfo=UTC)
    marks = MarkBook()
    marks.update(TICKER, 606.0 / ratio, at, "trade")
    tracker = IntradayPnlTracker(
        state,
        [PF],
        actions_for=lambda tickers: load_corporate_actions(lake, tickers),
        marks=marks,
        reference_prices=lake_reference_prices(lake),
        managed=managed,
    )
    [whole] = [b for b in tracker.books(at) if b.strategy_id == PORTFOLIO_BOOK]
    assert whole.start_value == pytest.approx(61_000.0)
    assert whole.pnl == pytest.approx(600.0)
    assert whole.gross_exposure == pytest.approx(60_600.0)


def test_the_prior_close_of_a_pence_quote_is_read_in_pounds(lake):
    lake.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = ?", [TICKER])
    daily(lake, {date(2026, 9, 22): 480.0})
    assert lake_reference_prices(lake)([TICKER], DAY) == {TICKER: pytest.approx(4.80)}


# ---- positions with no stop ------------------------------------------------------------


def uncovered(state, on=DAY):
    return unprotected_positions(
        state,
        PF,
        settings_for=lambda _sid: ProtectiveStopSettings(enabled=True),
        on=on,
        actions=None,
    )


def test_a_stop_for_the_old_share_count_covers_a_tenth(state):
    trade(state, "old", "buy", 100.0, 600.0, BEFORE)
    handled(state, 10.0)
    trade(state, "old:stop", "sell", 100.0, 55.0, DAY, stop_of="old", state_="accepted",
          fill=False)  # fmt: skip
    [p] = uncovered(state)
    assert (p.quantity, p.covered, p.reason) == (1_000.0, 100.0, "partial")

    said: list = []
    now = datetime(2026, 9, 24, 20, 0, tzinfo=UTC)
    out = alert_missing_stops(
        state, STOPS_ON, [PF], now=now, actions_for=lambda _: None, publish=said.append
    )
    assert [x.ticker for x in out.late] == [TICKER]
    [event] = said
    assert event.body.startswith("Part of AAA.US")


def test_a_position_partly_sold_after_the_split_keeps_its_entry(state):
    """100 bought, 10 for 1, 200 sold: 800 are left, and the ledger's own
    numbers must not read as a short of 100."""
    trade(state, "old", "buy", 100.0, 600.0, BEFORE)
    handled(state, 10.0)
    trade(state, "part", "sell", 200.0, 61.0, DAY)
    [p] = uncovered(state, on=DAY + timedelta(days=1))
    assert (p.quantity, p.entry_client_id, p.reason) == (800.0, "old", "not_placed")


def test_a_lost_stop_still_holds_a_book_partly_sold_after_the_split(state):
    trade(state, "old", "buy", 100.0, 600.0, BEFORE)
    handled(state, 10.0)
    trade(state, "part", "sell", 200.0, 61.0, DAY)
    trade(state, "old:stop", "sell", 800.0, 55.0, DAY, stop_of="old", fill=False)
    assert lost_stops(state, PF) == ("old:stop",)

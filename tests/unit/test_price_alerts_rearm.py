"""Price alerts that stay quiet and say why (REQ-NOTIF-PRICE-9, -10, -12,
-13, -15, -16): the re-arm band, the deep link, intraday checks on 1m
bars, tickers without closes, the currency in the text and run speed."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.price_alerts import AlertRule, Observation, check, run_price_alerts
from stonks.price_alerts.evaluate import (
    DEFAULT_REARM_PCT,
    NO_PRICE_FLAG_RUNS,
    rearmed,
    run_price_alerts_from,
)
from stonks.store.lake import DuckDBLake
from tests.unit.test_price_alerts import _add_rule, _bars, _user

NOW = datetime(2026, 4, 2, 22, 0, tzinfo=UTC)


@pytest.fixture
def lake(tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb")
    lk.migrate()
    yield lk
    lk.close()


@pytest.fixture
def state(tmp_path):
    from stonks.store.state import SqliteState

    st = SqliteState(tmp_path / "state.sqlite")
    st.migrate()
    yield st
    st.close()


def _rule(condition, **kw) -> AlertRule:
    return AlertRule(id="pal_1", owner_id="usr_a", condition=condition, tickers=("UP.US",), **kw)


def _obs(price: float, day: str = "2026-04-01") -> Observation:
    return Observation(ticker="UP.US", observed_at=day, price=price)


def _run(state, lake, day: str, sent: list, **kw):
    return run_price_alerts(
        state, lake, as_of=date.fromisoformat(day), publish=sent.append, now=NOW, **kw
    )


# ---- REQ-NOTIF-PRICE-9: the re-arm band ----------------------------------------------


def test_the_default_band_is_half_a_percent():
    assert DEFAULT_REARM_PCT == 0.5


def test_a_disarmed_crossing_never_fires():
    rule = _rule("crosses_above", level=100.0)
    assert check(rule, _obs(101.0), previous_price=99.0, armed=False) is None
    assert check(rule, _obs(101.0), previous_price=99.0, armed=True) is not None


def test_a_rule_rearms_only_past_the_band():
    above = _rule("crosses_above", level=100.0)
    assert not rearmed(above, 99.8)  # under the level, inside the band
    assert rearmed(above, 99.5)
    below = _rule("crosses_below", level=100.0, rearm_pct=2.0)
    assert not rearmed(below, 101.0)
    assert rearmed(below, 102.0)
    assert not rearmed(_rule("moves_pct", pct=5.0, window_days=5), 1.0)


def test_a_price_hovering_at_the_level_fires_once(state, lake):
    alice = _user(state, "alice")
    _add_rule(
        state,
        "pal_e",
        alice,
        "crosses_above",
        ticker="UP.US",
        level=100.0,
        trigger_mode="every",
        cooldown_hours=0,
    )
    sent: list = []
    days = [
        ("2026-03-30", 99.0),
        ("2026-03-31", 100.2),  # fires
        ("2026-04-01", 99.8),  # back under, inside the band
        ("2026-04-02", 100.3),  # crosses again: quiet
        ("2026-04-03", 99.4),  # past the band: armed again
        ("2026-04-06", 100.1),  # fires
    ]
    fired = []
    for day, close in days:
        _bars(lake, "UP.US", [(day, close)])
        fired.append(_run(state, lake, day, sent).fired)
    assert fired == [0, 1, 0, 0, 0, 1]


def test_a_rule_band_of_zero_fires_on_every_crossing(state, lake):
    alice = _user(state, "alice")
    _add_rule(
        state,
        "pal_e",
        alice,
        "crosses_above",
        ticker="UP.US",
        level=100.0,
        trigger_mode="every",
        cooldown_hours=0,
    )
    state.execute("UPDATE price_alert_rules SET rearm_pct = 0")
    sent: list = []
    fired = []
    for day, close in [("2026-03-30", 99.0), ("2026-03-31", 100.2), ("2026-04-01", 99.9)]:
        _bars(lake, "UP.US", [(day, close)])
        fired.append(_run(state, lake, day, sent).fired)
    _bars(lake, "UP.US", [("2026-04-02", 100.1)])
    fired.append(_run(state, lake, "2026-04-02", sent).fired)
    assert fired == [0, 1, 0, 1]


# ---- REQ-NOTIF-PRICE-15: the currency in the text -------------------------------------


def test_the_firing_states_the_level_in_the_instruments_currency():
    fired = check(
        _rule("crosses_above", level=100.0), _obs(101.0), previous_price=99.0, currency="GBX"
    )
    assert fired.title == "UP.US crossed above 100 GBX"
    assert fired.detail == "was 99 GBX, then 101 GBX, on the close of 2026-04-01"


def test_a_run_reads_the_currency_from_the_lake(state, lake):
    alice = _user(state, "alice")
    _bars(lake, "UP.US", [("2026-03-31", 99.0), ("2026-04-01", 101.0)])
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES ('UP.US', 'equity', 'USD')"
        " ON CONFLICT (id) DO UPDATE SET currency = 'USD'"
    )
    _add_rule(state, "pal_a", alice, "crosses_above", ticker="UP.US", level=100.0)
    sent: list = []
    _run(state, lake, "2026-04-01", sent)
    assert sent[0].title == "UP.US crossed above 100 USD"


# ---- REQ-NOTIF-PRICE-12: intraday on 1m bars -------------------------------------------


def _minute_bars(lake, ticker: str, bars: list[tuple[str, float]]) -> None:
    lake.upsert_bars(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "timestamp": pd.Timestamp(ts),
                    "open": c,
                    "high": c,
                    "low": c,
                    "close": c,
                    "adj_close": c,
                    "volume": 10,
                }
                for ts, c in bars
            ]
        ),
        Interval.parse("1m"),
    )


def _holder(state) -> str:
    """The person whose data key the stream uses (LEAD7)."""
    uid = _user(state, "alice")
    state.execute("UPDATE users SET role = 'admin' WHERE id = ?", [uid])
    return uid


def test_an_intraday_run_checks_only_the_holder_of_the_data_key(state, lake):
    """The vendor's prices during the day are for that person only
    (LEAD7). The daily close is for everyone."""
    _holder(state)
    bob = _user(state, "bob")
    _bars(lake, "UP.US", [("2026-04-01", 99.0)])
    _add_rule(state, "pal_b", bob, "crosses_above", ticker="UP.US", level=100.0)
    _minute_bars(lake, "UP.US", [("2026-04-02 14:31", 100.4)])
    now = datetime(2026, 4, 2, 14, 32, tzinfo=UTC)
    sent: list = []
    out = run_price_alerts(
        state, lake, as_of=date(2026, 4, 2), publish=sent.append, now=now, intraday=True
    )
    assert (out.rules, out.fired, sent) == (0, 0, [])
    _bars(lake, "UP.US", [("2026-04-02", 101.0)])
    assert _run(state, lake, "2026-04-02", sent).fired == 1


def test_an_intraday_run_checks_the_latest_minute_bar(state, lake):
    alice = _holder(state)
    _bars(lake, "UP.US", [("2026-03-31", 98.0), ("2026-04-01", 99.0)])
    _add_rule(
        state, "pal_a", alice, "crosses_above", ticker="UP.US", level=100.0, trigger_mode="every"
    )
    _minute_bars(lake, "UP.US", [("2026-04-02 14:30", 99.5), ("2026-04-02 14:31", 100.4)])
    sent: list = []
    now = datetime(2026, 4, 2, 14, 32, tzinfo=UTC)
    out = run_price_alerts(
        state, lake, as_of=date(2026, 4, 2), publish=sent.append, now=now, intraday=True
    )
    assert out.fired == 1
    assert sent[0].body.endswith("at 14:31 UTC on 2026-04-02")
    assert sent[0].dedupe_key == "price:pal_a:UP.US:2026-04-02T14:31:00Z"
    # The same minute again: nothing new.
    again = run_price_alerts(
        state, lake, as_of=date(2026, 4, 2), publish=sent.append, now=now, intraday=True
    )
    assert again.checked == 0
    # The day's close later is still checked, after every minute of the day.
    _bars(lake, "UP.US", [("2026-04-02", 101.0)])
    evening = _run(state, lake, "2026-04-02", sent)
    assert evening.checked == 1


def test_a_move_is_told_once_a_day_on_minute_bars(state, lake):
    """A rule from before the trigger modes fires every time and has no
    cooldown, so a move that stays true must not tell every new minute."""
    alice = _holder(state)
    _bars(lake, "UP.US", [("2026-03-26", 100.0), ("2026-04-01", 100.5)])
    _add_rule(
        state,
        "pal_m",
        alice,
        "moves_pct",
        ticker="UP.US",
        pct=5,
        window_days=5,
        trigger_mode="every",
    )
    sent: list = []

    def minute(day: int, clock: str, close: float) -> int:
        _minute_bars(lake, "UP.US", [(f"2026-04-0{day} {clock}", close)])
        now = datetime.fromisoformat(f"2026-04-0{day}T{clock}:30+00:00")
        return run_price_alerts(
            state, lake, as_of=date(2026, 4, day), publish=sent.append, now=now, intraday=True
        ).fired

    assert [
        minute(2, "14:30", 101.0),  # not yet
        minute(2, "14:31", 106.0),  # true: told
        minute(2, "14:32", 106.5),  # still true
        minute(2, "14:33", 104.0),  # false for a minute
        minute(2, "14:34", 106.2),  # true again the same day
    ] == [0, 1, 0, 0, 0]
    _bars(lake, "UP.US", [("2026-04-02", 104.0)])
    assert _run(state, lake, "2026-04-02", sent).fired == 0
    # The next day starts fresh.
    assert minute(3, "14:30", 111.0) == 1
    assert len(sent) == 2


def test_an_intraday_run_skips_tickers_without_minute_bars(state, lake):
    alice = _holder(state)
    _bars(lake, "UP.US", [("2026-03-31", 98.0), ("2026-04-01", 101.0)])
    _add_rule(state, "pal_a", alice, "crosses_above", ticker="UP.US", level=100.0)
    out = run_price_alerts(
        state, lake, as_of=date(2026, 4, 2), publish=[].append, now=NOW, intraday=True
    )
    assert (out.checked, out.fired, out.skipped_no_price) == (0, 0, 0)
    no_price = state.sql("SELECT no_price_runs FROM price_alert_rules")[0][0]
    assert no_price == 0


def test_a_minute_bar_after_now_is_not_read(state, lake):
    alice = _holder(state)
    _bars(lake, "UP.US", [("2026-04-01", 99.0)])
    _add_rule(state, "pal_a", alice, "crosses_above", ticker="UP.US", level=100.0)
    _minute_bars(lake, "UP.US", [("2026-04-02 15:00", 101.0)])
    now = datetime(2026, 4, 2, 14, 0, tzinfo=UTC)
    out = run_price_alerts(
        state, lake, as_of=date(2026, 4, 2), publish=[].append, now=now, intraday=True
    )
    assert out.checked == 0


# ---- REQ-NOTIF-PRICE-13: tickers with no close ----------------------------------------


def test_a_rule_without_closes_is_flagged_after_five_runs(state, lake):
    alice = _user(state, "alice")
    _add_rule(state, "pal_x", alice, "crosses_above", ticker="GONE.US", level=10.0)
    start = date(2026, 4, 1)
    for i in range(NO_PRICE_FLAG_RUNS):
        out = run_price_alerts(
            state, lake, as_of=start + timedelta(days=i), publish=[].append, now=NOW
        )
        assert out.no_price_tickers == ("GONE.US",)
    row = state.sql("SELECT * FROM price_alert_rules WHERE id = 'pal_x'")[0]
    assert row["no_price_runs"] == NO_PRICE_FLAG_RUNS
    assert json.loads(row["no_price_tickers_json"]) == ["GONE.US"]
    assert out.flagged_no_price == 1
    # A close turns up: the count starts again.
    _bars(lake, "GONE.US", [("2026-04-06", 9.0)])
    run_price_alerts(state, lake, as_of=date(2026, 4, 6), publish=[].append, now=NOW)
    row = state.sql("SELECT * FROM price_alert_rules WHERE id = 'pal_x'")[0]
    assert row["no_price_runs"] == 0 and row["no_price_tickers_json"] is None


# ---- REQ-NOTIF-PRICE-16: 200 rules for 20 people in time, lake read only ---------------


def _seed_load(state, lake, people: int = 20, per_person: int = 200) -> None:
    tickers = [f"T{i:03d}.US" for i in range(100)]
    start = date(2026, 1, 1)
    frames = []
    for t in tickers:
        for d in range(90):
            c = 100.0 + (d % 7) - 3
            frames.append((t, start + timedelta(days=d), c))
    lake.upsert_prices(
        pd.DataFrame(
            [
                {
                    "ticker": t,
                    "date": d,
                    "open": c,
                    "high": c,
                    "low": c,
                    "close": c,
                    "adj_close": c,
                    "volume": 1,
                }
                for t, d, c in frames
            ]
        )
    )
    for p in range(people):
        owner = _user(state, f"p{p}")
        state.execute(
            "INSERT INTO watchlists (id, owner_id, name, tickers_json, created_at, updated_at)"
            " VALUES (?, ?, 'mine', ?, 'x', 'x')",
            [f"wl_{p}", owner, json.dumps(tickers[:50])],
        )
        for r in range(per_person):
            rid = f"pal_{p}_{r}"
            if r % 20 == 0:
                _add_rule(
                    state,
                    rid,
                    owner,
                    "crosses_above",
                    watchlist=f"wl_{p}",
                    level=101.0,
                    trigger_mode="every",
                )
            elif r % 3 == 0:
                _add_rule(
                    state,
                    rid,
                    owner,
                    "moves_pct",
                    ticker=tickers[r % 100],
                    pct=3.0,
                    window_days=5,
                    trigger_mode="every",
                )
            else:
                _add_rule(
                    state,
                    rid,
                    owner,
                    "crosses_below",
                    ticker=tickers[r % 100],
                    level=98.5,
                    trigger_mode="every",
                )


def test_the_full_rule_cap_for_twenty_people_runs_fast_and_reads_the_lake_once(
    state, lake, tmp_path
):
    _seed_load(state, lake)
    path = tmp_path / "lake.duckdb"
    lake.close()
    opened: list[bool] = []
    open_now: list[int] = [0]

    @contextmanager
    def open_lake():
        reader = DuckDBLake(path, read_only=True)
        opened.append(reader.read_only)
        open_now[0] += 1
        try:
            yield reader
        finally:
            open_now[0] -= 1
            reader.close()

    def publish(_event):
        assert open_now[0] == 0, "the lake is still open while firings are written"

    days = [date(2026, 3, 30), date(2026, 3, 31)]
    started = time.perf_counter()
    for day in days:
        out = run_price_alerts_from(state, open_lake, as_of=day, publish=publish, now=NOW)
        assert out.rules == 4000
    elapsed = time.perf_counter() - started
    assert opened == [True, True]
    assert out.fired > 0
    # The row's bar is 2 minutes per run. A test machine shares its cores,
    # so the test asks for a fraction of that.
    assert elapsed / len(days) < 30.0, f"{elapsed / len(days):.1f}s per run"

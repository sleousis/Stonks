"""EarningsDrift: post-earnings announcement drift, read point in time (P12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies.examples.earnings_drift import EarningsDrift

BASE = date(2025, 1, 6)
N_PEERS = 25


def _weekday(day: date) -> date:
    return pd.Timestamp(np.busday_offset(np.datetime64(day), 0, roll="forward")).date()


def _sessions_after(day: date, n: int) -> date:
    return pd.Timestamp(np.busday_offset(np.datetime64(day), n, roll="forward")).date()


def _row(ticker: str, q: int, report: date, actual: float | None, timing: str | None) -> dict:
    return {
        "ticker": ticker,
        "period_end": BASE - timedelta(days=30) + timedelta(days=91 * q),
        "report_date": report,
        "before_after_market": timing,
        "currency": "USD",
        "eps_estimate": 1.0,
        "eps_actual": actual,
        "eps_difference": None if actual is None else actual - 1.0,
        "surprise_percent": None,
        "source": "t",
        "updated_at": datetime(2026, 9, 1),
    }


def _history(ticker: str, offset: int, last: float | None, timing: str | None) -> list[dict]:
    """Five ordinary quarters, then a sixth with surprise ``last``."""
    rows = []
    for q in range(6):
        report = _weekday(BASE + timedelta(days=91 * q + offset))
        actual = 1.0 + 0.01 * ((offset + q) % 5 - 2) if q < 5 else last
        rows.append(_row(ticker, q, report, None if actual is None else actual, timing))
    return rows


WIN_DAY = _weekday(BASE + timedelta(days=455 + 30))


def _rows(future: bool) -> list[dict]:
    rows = []
    for i in range(N_PEERS):
        rows += _history(f"P{i:02d}.US", i, 1.0 + 0.01 * (i % 5 - 2), "before")
    rows += _history("WIN.US", 30, 1.5, "after")  # a huge beat after the close
    rows += _history("MEH.US", 30, 1.0, "after")  # met the estimate
    rows += _history("NOW.US", 30, 1.5, "during")  # a beat in the session
    # an upcoming report: an estimate, no actual yet
    rows.append(_row("WIN.US", 6, _weekday(WIN_DAY + timedelta(days=91)), None, "before"))
    if future:
        # reports after the decision day that would flip every answer
        rows.append(_row("MEH.US", 7, _sessions_after(WIN_DAY, 5), 9.0, "before"))
        rows.append(_row("WIN.US", 7, _sessions_after(WIN_DAY, 6), -9.0, "before"))
        rows.append(_row("P00.US", 7, _sessions_after(WIN_DAY, 5), 9.0, None))
    return rows


def _lake(future: bool) -> DuckDBLake:
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    frame = pd.DataFrame(_rows(future))
    db.con.register("_e", frame)
    db.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    db.con.unregister("_e")
    return db


@pytest.fixture(scope="module")
def lakes():
    past, planted = _lake(False), _lake(True)
    yield past, planted
    past.close()
    planted.close()


def _at(lake, day: date, ticker: str, params: dict | None = None, interval=Interval.DAY_1):
    stamp = datetime.combine(day, datetime.min.time())
    view = PitSession(lake).at(stamp, decision_interval=interval)
    return EarningsDrift(params or {}).estimate_return(ticker, stamp, view)


def test_catalogued_with_a_plain_card():
    cls = strategy_catalog()["earnings_drift"]
    assert cls is EarningsDrift
    assert cls.title and cls.summary
    assert cls.applicable_asset_classes == ("equity",)
    spec = {s.name: s for s in cls.parameter_spec()}
    assert spec["hold_days"].default == 40


def test_a_top_bucket_beat_is_held_for_hold_days_from_the_first_session_after_it(lakes):
    past, _ = lakes
    assert _at(past, WIN_DAY - timedelta(days=1), "WIN.US") is None  # not out yet
    score = _at(past, WIN_DAY, "WIN.US")  # out after the close, bought at the next open
    assert score is not None and score > 0
    first = _sessions_after(WIN_DAY, 1)  # the first session that can react
    assert _at(past, _sessions_after(first, 39), "WIN.US") == pytest.approx(score)
    assert _at(past, _sessions_after(first, 40), "WIN.US") is None
    assert _at(past, WIN_DAY, "WIN.US", {"hold_days": 5}) is not None
    assert _at(past, _sessions_after(first, 5), "WIN.US", {"hold_days": 5}) is None


def test_a_report_in_line_with_the_estimate_is_no_pick(lakes):
    past, _ = lakes
    assert _at(past, WIN_DAY, "MEH.US") is None


def test_a_report_out_in_the_session_counts_only_after_that_session_closes(lakes):
    past, _ = lakes
    assert _at(past, WIN_DAY, "NOW.US") is not None  # daily: decided at the close
    # mid-session the report is not out yet
    noon = datetime.combine(WIN_DAY, datetime.min.time()) + timedelta(hours=15)
    view = PitSession(past).at(noon, decision_interval=Interval.HOUR_1)
    assert EarningsDrift({}).estimate_return("NOW.US", noon, view) is None


def test_too_few_peers_or_too_little_history_is_no_pick(lakes):
    past, _ = lakes
    assert _at(past, WIN_DAY, "WIN.US", {"min_peers": N_PEERS + 10}) is None
    assert _at(past, WIN_DAY, "NONE.US") is None


def test_no_look_ahead_reports_after_the_decision_change_nothing(lakes):
    past, planted = lakes
    for day in (WIN_DAY, _sessions_after(WIN_DAY, 1), _sessions_after(WIN_DAY, 2)):
        for ticker in ("WIN.US", "MEH.US", "NOW.US", "P00.US"):
            assert _at(past, day, ticker) == _at(planted, day, ticker), (day, ticker)


def test_no_look_ahead_on_a_raw_lake_too(lakes):
    """Handed the lake itself, the strategy still reads only reports out by
    the end of the decision day."""
    past, planted = lakes
    s = EarningsDrift({})
    for day in (WIN_DAY, _sessions_after(WIN_DAY, 1), _sessions_after(WIN_DAY, 2)):
        for ticker in ("WIN.US", "MEH.US", "P00.US"):
            assert s.estimate_return(ticker, day, planted) == s.estimate_return(ticker, day, past)
            assert s.estimate_return(ticker, day, past) == _at(past, day, ticker)


def test_a_lake_without_calendars_gives_no_pick():
    assert EarningsDrift({}).estimate_return("WIN.US", WIN_DAY, object()) is None


def test_decide_buys_new_picks_equally_and_sells_the_rest():
    s = EarningsDrift({})
    book = Portfolio(cash=1000.0, positions={"OLD.US": 5.0})
    orders = s.decide(
        [(3.0, "A.US"), (2.0, "B.US")], book, {"A.US": 10.0, "B.US": 20.0}, date(2026, 5, 7)
    )
    by = {(o.side, o.ticker): o.quantity for o in orders}
    assert by == {("sell", "OLD.US"): 5.0, ("buy", "A.US"): 50.0, ("buy", "B.US"): 25.0}


def test_a_universe_sets_the_peers_and_the_names(lakes):
    past, _ = lakes
    peers = ",".join(f"P{i:02d}.US" for i in range(N_PEERS))
    assert _at(past, WIN_DAY, "WIN.US", {"universe": f"{peers},WIN.US"}) is not None
    assert _at(past, WIN_DAY, "WIN.US", {"universe": peers}) is None  # not in it
    few = ",".join(f"P{i:02d}.US" for i in range(5))
    assert _at(past, WIN_DAY, "WIN.US", {"universe": f"{few},WIN.US"}) is None  # too few peers


# ---- a long run: bounded memo, same picks (job_47ea38ab) ---------------------------


def _busy_calendar(n_tickers: int = 60, quarters: int = 12) -> pd.DataFrame:
    """Reports on many days: every company reports each quarter on its own
    day, with a timing that varies, so the visible rows grow nearly daily."""
    rng = np.random.default_rng(7)
    timings = ["before", "after", "during", None]
    rows = []
    for i in range(n_tickers):
        offset = int(rng.integers(0, 91))
        for q in range(quarters):
            report = _weekday(date(2022, 1, 3) + timedelta(days=91 * q + offset))
            estimate = float(rng.normal(1.0, 0.3))
            row = _row(f"B{i:03d}.US", q, report, estimate + float(rng.normal(0, 0.05)), None)
            row["before_after_market"] = timings[(i + q) % 4]
            row["eps_estimate"] = estimate
            rows.append(row)
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def busy():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    frame = _busy_calendar()
    db.con.register("_e", frame)
    db.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    db.con.unregister("_e")
    yield db, frame
    db.close()


def _reference(frame: pd.DataFrame, stamp: datetime) -> dict[str, float]:
    """Each company's pick on ``stamp`` worked out from scratch with plain
    pandas, no memo: the strategy's rules as the module doc states them."""
    days = pd.to_datetime(frame["report_date"])
    offsets = {"before": timedelta(hours=14, minutes=30), "during": timedelta(hours=21)}
    known = days + pd.to_timedelta(
        [offsets.get(str(t), timedelta(days=1)) for t in frame["before_after_market"]]
    )
    reach = pd.Timestamp(stamp + timedelta(days=1))  # a daily decision sees its whole day
    seen = frame.loc[(known <= reach).to_numpy()]
    df = pd.DataFrame(
        {
            "ticker": seen["ticker"].astype(str),
            "report_date": pd.to_datetime(seen["report_date"]),
            "timing": seen["before_after_market"].astype(object),
            "surprise": seen["eps_actual"].astype(float) - seen["eps_estimate"].astype(float),
        }
    ).sort_values(["ticker", "report_date"], kind="stable")
    spread = df.groupby("ticker")["surprise"].transform(
        lambda s: s.shift(1).rolling(8, min_periods=4).std()
    )
    df["sue"] = (df["surprise"] / np.maximum(spread, 0.01)).where(spread.notna())
    picks: dict[str, float] = {}
    for ticker, mine in df.groupby("ticker"):
        last = mine.iloc[-1]
        sue = float(last["sue"])
        if not np.isfinite(sue) or sue <= 0:
            continue
        report = last["report_date"]
        react = report if last["timing"] in ("before", "during") else report + timedelta(days=1)
        start = np.busday_offset(np.datetime64(react.date(), "D"), 0, roll="forward")
        if np.busday_count(start, np.datetime64(stamp.date(), "D")) >= 40:
            continue
        window = (df["report_date"] >= report - timedelta(days=90)) & (df["report_date"] < report)
        peers = df.loc[window & df["sue"].notna(), "sue"].to_numpy(dtype=float)
        if len(peers) >= 20 and sue >= float(np.quantile(peers, 0.9)):
            picks[str(ticker)] = sue
    return picks


def _run_days() -> list[datetime]:
    days = pd.bdate_range("2023-12-01", "2024-06-28")
    return [datetime.combine(d.date(), datetime.min.time()) for d in days]


def _frames_in(value: object, seen: set[int] | None = None) -> int:
    """DataFrames held by ``value``, through dicts, sequences and objects."""
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    if isinstance(value, pd.DataFrame):
        return 1
    if isinstance(value, dict):
        return sum(_frames_in(v, seen) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return sum(_frames_in(v, seen) for v in value)
    fields = getattr(value, "__dict__", None) or {
        n: getattr(value, n) for n in getattr(value, "__slots__", ()) if hasattr(value, n)
    }
    return sum(_frames_in(v, seen) for v in fields.values())


def test_a_long_run_holds_one_scored_table_not_one_per_day(busy):
    """A backtest keeps one memo for its whole run. It held a scored copy of
    the calendar for every day the visible reports changed, so a two year
    S&P 500 run grew past the app's memory limit (job_47ea38ab)."""
    lake, _ = busy
    session = PitSession(lake)
    s = EarningsDrift({})
    tickers = [f"B{i:03d}.US" for i in range(60)]
    for stamp in _run_days():
        view = session.at(stamp, decision_interval=Interval.DAY_1)
        for ticker in tickers:
            s.estimate_return(ticker, stamp, view)
    assert _frames_in(dict(s._memo)) <= 1


def test_a_long_run_picks_what_a_fresh_reading_of_each_day_picks(busy):
    """The memo changes nothing: every day's picks match the rules worked out
    from scratch on that day's reports."""
    lake, frame = busy
    session = PitSession(lake)
    s = EarningsDrift({})
    tickers = [f"B{i:03d}.US" for i in range(60)]
    picks = 0
    for stamp in _run_days():
        view = session.at(stamp, decision_interval=Interval.DAY_1)
        want = _reference(frame, stamp)
        for ticker in tickers:
            got = s.estimate_return(ticker, stamp, view)
            assert got == want.get(ticker), (stamp, ticker)
            picks += got is not None
    assert picks > 50  # the fixture really picks

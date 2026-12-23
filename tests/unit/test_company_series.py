"""The whole-series form of the company figures (REQ-FLOW-LIVE-13).

The reference is the path a backtest takes: one point-in-time view per
decision and :class:`FundamentalsReader` for the last two bars of the window.
The lake holds restatements seen later, reports with no filing date, annual
reports, share counts, splits, late starts and gaps in the dates."""

from __future__ import annotations

import math
import pickle
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.pit import PitSession
from stonks.strategies._common import decision_interval
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import FUNDAMENTAL_KINDS
from stonks.strategies.rules.company import CompanyFigures, CompanyReports
from stonks.strategies.rules.interpreter import snapshot
from stonks.strategies.rules.series import NameBars, measure_series, rule_series
from stonks.strategies.rules.spec import FundamentalIndicator, validate_spec
from tests.unit.test_quality_value import _quarter

TICKER = "AAA.US"
START = pd.Timestamp("2020-06-01")
BARS = 420
WINDOW = 6
DAY = Interval.DAY_1
TABLES = ("income_statement", "balance_sheet", "cash_flow_statement")


def _over(figure: str, limit: float) -> dict[str, Any]:
    return {
        "type": "compare",
        "left": {"type": "indicator", "id": figure},
        "op": ">",
        "right": {"type": "constant", "value": limit},
    }


def _spec(kinds: tuple[str, ...] = FUNDAMENTAL_KINDS, **overrides: Any) -> dict[str, Any]:
    first = kinds[0]
    rest = [_over(k, -1e9) for k in kinds[1:]]
    return {
        "version": 1,
        "indicators": [
            *({"id": k, "kind": k} for k in kinds),
            {"id": "avg", "kind": "sma", "period": 5},
        ],
        # every figure is used: a rule never reads one it does not
        "entry": {
            "type": "all",
            "conditions": [_over(first, 0.01), {"type": "any", "conditions": rest}],
        },
        "rank": {"by": first},
        **overrides,
    }


def _company(lake: Any, seed: int, interval: Interval = DAY) -> pd.DataFrame:
    """One company with everything that can change its figures."""
    rng = np.random.default_rng(seed)
    step = pd.Timedelta(interval.to_timedelta())
    if interval == DAY:
        days = pd.bdate_range(START, periods=int(BARS * 1.4))
    else:
        days = pd.DatetimeIndex(
            [
                d + pd.Timedelta(hours=14) + step * k
                for d in pd.bdate_range(START, periods=BARS // 4)
                for k in range(5)
            ]
        )
    stamps = days[np.sort(rng.choice(len(days), size=min(BARS, len(days)), replace=False))]
    n = len(stamps)
    close = 20.0 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
    lake.upsert_bars(
        pd.DataFrame(
            {
                "ticker": TICKER,
                "timestamp": stamps,
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "adj_close": close,
                "volume": 1000,
            }
        ),
        interval,
    )
    first_day = stamps[0].date()
    quarters = [
        d.date() for d in pd.date_range(START - pd.Timedelta(days=600), periods=14, freq="QE")
    ]
    for i, pe in enumerate(quarters):
        if i == 9:
            continue  # a quarter the vendor never sent: no sum of four around it
        filed = None if i % 5 == 3 else pe + timedelta(days=int(rng.integers(-3, 70)))
        _quarter(
            lake,
            TICKER,
            pe,
            filing_date=filed,
            revenue=float(rng.uniform(50, 150)),
            gross_profit=float(rng.uniform(10, 40)),
            net_income=float(rng.uniform(-5, 20)),
            fcf=float(rng.uniform(-5, 20)),
            equity=float(rng.uniform(-20, 300)),
            assets=float(rng.uniform(300, 500)),
            liabilities=float(rng.uniform(50, 600)),
            shares=None if i % 4 == 1 else 100.0,  # type: ignore[arg-type]
        )
    for pe in (quarters[3], quarters[7]):
        _quarter(
            lake,
            TICKER,
            pe,
            filing_date=pe + timedelta(days=80),
            frequency="A",
            net_income=float(rng.uniform(5, 90)),
        )
    for table in TABLES:  # as if Stonks had seen each report on its filing day
        lake.con.execute(
            f"UPDATE {table}_versions SET known_at = "
            "CAST(COALESCE(filing_date, period_end) AS TIMESTAMP)"
        )
    for _ in range(6):  # restatements seen later, some at an hour of the day
        table = TABLES[int(rng.integers(0, 3))]
        rows = lake.get_statement_history(table, TICKER).drop(columns=["available_date"])
        row = rows.iloc[[int(rng.integers(0, len(rows)))]].copy()
        for col in ("net_income", "free_cash_flow", "total_stockholder_equity"):
            if col in row and rng.random() < 0.9:
                row[col] = float(rng.uniform(-10, 250))
        seen = datetime.combine(first_day, datetime.min.time()) + timedelta(
            days=int(rng.integers(5, 500)), hours=int(rng.integers(0, 24))
        )
        getattr(lake, f"upsert_{table}")(row, known_at=seen)
    lake.upsert_shares_outstanding(
        pd.DataFrame(
            {
                "ticker": TICKER,
                "date": [q + timedelta(days=int(rng.integers(0, 20))) for q in quarters[::2]],
                "shares": rng.uniform(80, 120, len(quarters[::2])),
            }
        )
    )
    lake.upsert_stock_splits(
        pd.DataFrame(
            {
                "ticker": TICKER,
                "date": [stamps[n // 3].date(), stamps[2 * n // 3].date()],
                "ratio": [4.0, 0.5],
            }
        )
    )
    return lake.get_bars(TICKER, interval, datetime(1990, 1, 1), datetime(2200, 1, 1))


def _name_bars(lake: Any, frame: pd.DataFrame) -> NameBars:
    events = LakeCorporateActions(lake).load([TICKER]).for_ticker(TICKER)
    return NameBars.of(TICKER, frame, events)


class _BarByBar(RuleStrategy):
    """Every window worked out on its own, without the memo either."""

    use_whole_series = False

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._memo = None


def _expected(lake: Any, frame: pd.DataFrame, interval: Interval) -> list[dict[str, Any] | None]:
    """What the rule reads on every bar: the window of its last bars through
    the decision's own view."""
    strategy = _BarByBar({"spec": _spec(interval=interval.code)})
    session = PitSession(lake)
    out = []
    with decision_interval(interval):
        for ts in frame["timestamp"]:
            at = pd.Timestamp(ts).to_pydatetime()
            view = session.at(at, decision_interval=interval)
            bars = strategy._bar_caches.for_lake(view).last_n_bars(TICKER, interval, at, WINDOW)
            out.append(snapshot(strategy.spec, bars, strategy._figures(TICKER, at, view, bars)))
    return out


def _same(a: float, b: float) -> bool:
    return (math.isnan(a) and math.isnan(b)) or a == b


@pytest.mark.parametrize("interval", ["1d", "1h"])
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_a_figure_gives_the_backtests_value_at_every_bar(
    lake: Any, seed: int, interval: str
) -> None:
    every = Interval.parse(interval)
    frame = _company(lake, seed, every)
    bars = _name_bars(lake, frame)
    company = CompanyFigures(CompanyReports.read(lake, TICKER), every)
    wanted = _expected(lake, frame, every)
    assert len(wanted) == len(bars)
    known = changes = 0
    for kind in FUNDAMENTAL_KINDS:
        ind = FundamentalIndicator(id=kind, kind=kind)  # type: ignore[arg-type]
        pair = measure_series(ind, bars, WINDOW, company=company)
        for i, values in enumerate(wanted):
            if values is None:  # the average is warming up: no figure was read
                continue
            previous, current = values[kind]
            assert _same(pair.current[i], current), (kind, i, pair.current[i], current)
            assert _same(pair.previous[i], previous), (kind, i, pair.previous[i], previous)
            known += not math.isnan(current)
            changes += not _same(current, previous)
    assert known > 100 and changes > 10, "the lake has figures that change"


def test_a_start_later_in_the_history_gives_the_same_values(lake: Any) -> None:
    bars = _name_bars(lake, _company(lake, 5))
    reports = CompanyReports.read(lake, TICKER)
    ind = FundamentalIndicator(id="ey", kind="earnings_yield")
    whole = measure_series(ind, bars, WINDOW, company=CompanyFigures(reports, DAY))
    part = measure_series(
        ind, bars, WINDOW, start=150, stop=300, company=CompanyFigures(reports, DAY)
    )
    np.testing.assert_array_equal(whole.current[150:300], part.current)
    np.testing.assert_array_equal(whole.previous[150:300], part.previous)


def test_reports_travel_to_the_worker_and_know_their_content(lake: Any) -> None:
    """The preview worker gets them pickled, and keys its kept series on them."""
    _company(lake, 6)
    reports = CompanyReports.read(lake, TICKER)
    back = pickle.loads(pickle.dumps(reports))
    assert back.fingerprint == reports.fingerprint
    rows = lake.get_statement_history("income_statement", TICKER).drop(columns=["available_date"])
    rows = rows.iloc[[2]].assign(net_income=987.0)
    lake.upsert_income_statement(rows, known_at=datetime(2021, 5, 1))
    assert CompanyReports.read(lake, TICKER).fingerprint != reports.fingerprint


def test_a_company_with_no_reports_has_no_figures(lake: Any) -> None:
    frame = _company(lake, 7)
    bars = _name_bars(lake, frame)
    ind = FundamentalIndicator(id="roe", kind="roe")
    for company in (None, CompanyFigures(CompanyReports.read(lake, "NONE.US"), DAY)):
        pair = measure_series(ind, bars, WINDOW, company=company)
        assert np.isnan(pair.current).all() and np.isnan(pair.previous).all()
        assert len(pair.current) == len(bars)


def test_a_lake_without_statements_reads_as_no_reports() -> None:
    reports = CompanyReports.read(object(), TICKER)
    assert reports.empty


# ---- cut off and scrambled later reports (REQ-FLOW-TIME-2) -----------------------------


@pytest.mark.parametrize("kind", FUNDAMENTAL_KINDS)
def test_later_reports_never_change_an_earlier_figure(lake: Any, kind: str) -> None:
    """Everything Stonks learns after the cut (reports, restatements, share
    counts, splits) is cut off, then scrambled: no earlier value moves."""
    bars = _name_bars(lake, _company(lake, 8))
    cut_at = 260
    day = pd.Timestamp(bars.timestamps[cut_at - 1]).to_pydatetime()
    after = day + timedelta(days=1)  # known when that day's bar closes
    ind = FundamentalIndicator(id="m", kind=kind)  # type: ignore[arg-type]
    before = bars.upto(cut_at)

    def series() -> Any:
        company = CompanyFigures(CompanyReports.read(lake, TICKER), DAY)
        return measure_series(ind, before, WINDOW, company=company)

    full = series()
    assert np.isfinite(full.current).sum() > 50
    hidden = "known_at > ? OR COALESCE(filing_date, period_end + INTERVAL 89 DAY) >= ?"
    for table in TABLES:
        for name in (table, f"{table}_versions"):
            seen = hidden if name.endswith("versions") else hidden.split(" OR ")[1]
            args = [after, day.date()] if name.endswith("versions") else [day.date()]
            cols = {
                "income_statement": "net_income = 1e6, gross_profit = -3, revenue = 7",
                "balance_sheet": "total_assets = 3, total_liabilities = 9, "
                "total_stockholder_equity = 5, common_stock_shares_outstanding = 1",
                "cash_flow_statement": "free_cash_flow = 1e6",
            }[table]
            changed = lake.con.execute(f"SELECT count(*) FROM {name} WHERE {seen}", args).fetchone()
            assert changed[0] > 0, name
            lake.con.execute(f"UPDATE {name} SET {cols} WHERE {seen}", args)
    lake.con.execute(
        "UPDATE shares_outstanding SET shares = 1 WHERE date > ?", [day.date() - timedelta(days=45)]
    )
    lake.con.execute("UPDATE stock_splits SET ratio = 50 WHERE date > ?", [day.date()])
    scrambled = series()
    np.testing.assert_array_equal(full.current, scrambled.current)
    np.testing.assert_array_equal(full.previous, scrambled.previous)
    lake.con.execute("DELETE FROM shares_outstanding WHERE date > ?", [day.date()])
    lake.con.execute("DELETE FROM stock_splits WHERE date > ?", [day.date()])
    for table in TABLES:
        lake.con.execute(f"DELETE FROM {table}_versions WHERE {hidden}", [after, day.date()])
        lake.con.execute(f"DELETE FROM {table} WHERE {hidden.split(' OR ')[1]}", [day.date()])
    np.testing.assert_array_equal(full.current, series().current)


# ---- a whole rule and a run ------------------------------------------------------------


def test_a_rule_reading_a_figure_has_its_whole_series(lake: Any) -> None:
    bars = _name_bars(lake, _company(lake, 9))
    spec = validate_spec(_spec())
    company = CompanyFigures(CompanyReports.read(lake, TICKER), DAY)
    series = rule_series(spec, bars, company=company)
    assert series.ready[4:].all(), "an unknown figure never stops the rule from being read"
    assert series.buy.any() and not series.buy.all()
    assert not rule_series(spec, bars).buy.any(), "no reports: unknown, so no buy"


@pytest.mark.parametrize("seed", [11, 12])
def test_a_run_scores_the_same_with_and_without_the_whole_series(
    lake: Any, seed: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _company(lake, seed)
    spec = _spec(
        exit={
            "type": "compare",
            "left": {"type": "indicator", "id": "leverage"},
            "op": "crosses_above",
            "right": {"type": "constant", "value": 0.9},
        }
    )
    read: list[int] = []
    real = RuleStrategy._figures
    monkeypatch.setattr(
        RuleStrategy, "_figures", lambda self, *a, **k: (read.append(1), real(self, *a, **k))[1]
    )

    def scores(cls: type[RuleStrategy]) -> list[Any]:
        strategy, session, out = cls({"spec": spec}), PitSession(lake), []
        with decision_interval(DAY):
            for ts in frame["timestamp"].iloc[100:300]:
                at = pd.Timestamp(ts).to_pydatetime()
                view = session.at(at, decision_interval=DAY)
                out.append(strategy.estimate_return(TICKER, at, view))
                evals = strategy._evals.get(TICKER)
                out.append(None if evals is None else (evals.entry, evals.exit))
        return out

    fast = scores(RuleStrategy)
    assert len(read) == 1, "only the first decision reads its window"
    assert fast == scores(_BarByBar)
    assert any(s is not None for s in fast[::2])


def test_a_decision_on_a_day_without_a_bar_reads_its_window(lake: Any) -> None:
    """A stock with no bar today is judged on what is known today, not on
    its last bar's day, so the series does not answer for it."""
    frame = _company(lake, 13)
    session = PitSession(lake)
    fast, plain = RuleStrategy({"spec": _spec()}), _BarByBar({"spec": _spec()})
    last = pd.Timestamp(frame["timestamp"].iloc[-1]).to_pydatetime()
    days = [last - timedelta(days=k) for k in range(40, 0, -1)] + [
        last + timedelta(days=k) for k in range(20)
    ]
    with decision_interval(DAY):
        for at in days:
            view = session.at(at, decision_interval=DAY)
            assert fast.estimate_return(TICKER, at, view) == plain.estimate_return(TICKER, at, view)


def test_the_latest_day_reads_reports_as_known_then(lake: Any) -> None:
    """The bug this form replaces: the day view read the restated row."""
    days = pd.bdate_range("2024-01-02", periods=60)
    lake.upsert_bars(
        pd.DataFrame(
            {
                "ticker": TICKER,
                "timestamp": days,
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "adj_close": 10.0,
                "volume": 1000,
            }
        ),
        DAY,
    )
    quarters = [date(2023, 3, 31), date(2023, 6, 30), date(2023, 9, 30), date(2023, 12, 31)]
    _quarter(lake, TICKER, quarters, filing_date=date(2024, 1, 10))
    for table in TABLES:
        lake.con.execute(f"UPDATE {table}_versions SET known_at = CAST(filing_date AS TIMESTAMP)")
    rows = lake.get_statement_history("income_statement", TICKER).drop(columns=["available_date"])
    lake.upsert_income_statement(rows.assign(net_income=-10.0), known_at=datetime(2024, 2, 20, 9))
    bars = _name_bars(lake, lake.get_bars(TICKER, DAY, datetime(1990, 1, 1), datetime(2200, 1, 1)))
    company = CompanyFigures(CompanyReports.read(lake, TICKER), DAY)
    roe = measure_series(FundamentalIndicator(id="roe", kind="roe"), bars, WINDOW, company=company)
    by_day = {str(t)[:10]: v for t, v in zip(bars.timestamps, roe.current, strict=True)}
    assert math.isnan(by_day["2024-01-10"]), "filed that day: used from the next one"
    assert by_day["2024-01-11"] == pytest.approx(0.2)
    assert by_day["2024-02-19"] == pytest.approx(0.2)
    assert by_day["2024-02-20"] == pytest.approx(-0.2)

"""The whole-series form of the company figures (REQ-FLOW-LIVE-13).

The reference is the path a backtest takes: one point-in-time view per
decision and :class:`FundamentalsReader` for the last two bars of the window.
The lake holds restatements seen later, reports with no filing date, annual
reports, share counts, splits, late starts and gaps in the dates, with and
without the figures as filed with the SEC on top."""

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
from stonks.store.filed_quarters import with_worked_out_quarters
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


#: line item -> (element, unit, what a synthetic company files, a flow?)
FILED = {
    "revenue": ("us-gaap:Revenues", "USD", (50, 150), True),
    "gross_profit": ("us-gaap:GrossProfit", "USD", (10, 40), True),
    "net_income": ("us-gaap:NetIncomeLoss", "USD", (-5, 20), True),
    "operating_cash_flow": (
        "us-gaap:NetCashProvidedByUsedInOperatingActivities",
        "USD",
        (5, 30),
        True,
    ),
    "capital_expenditures": (
        "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
        "USD",
        (1, 9),
        True,
    ),
    "total_assets": ("us-gaap:Assets", "USD", (300, 500), False),
    "total_liabilities": ("us-gaap:Liabilities", "USD", (50, 600), False),
    "total_stockholder_equity": ("us-gaap:StockholdersEquity", "USD", (-20, 300), False),
    "common_stock_shares_outstanding": (
        "us-gaap:CommonStockSharesOutstanding",
        "shares",
        (80, 120),
        False,
    ),
    # no figure reads these, and each can bring a period of its own
    "research_development": (
        "us-gaap:ResearchAndDevelopmentExpense",
        "USD",
        (1, 5),
        True,
    ),
    "inventory": ("us-gaap:InventoryNet", "USD", (1, 5), False),
}


def _filings(lake: Any, seed: int) -> None:
    """The company's own filings with the SEC on top of the vendor's
    statements: figures the vendor has too, quarters it lacks, period ends a
    few days off, a later filing that restates an earlier figure, and filings
    known by their day only (REQ-LEAD-HIST-12)."""
    rng = np.random.default_rng(1000 + seed)
    ends = [d.date() for d in pd.date_range(START - pd.Timedelta(days=600), periods=15, freq="QE")]
    rows: list[dict[str, Any]] = []

    def file(items: list[str], end: date, days: int, filed: date, form: str) -> None:
        number = f"0000000001-{len(rows):08d}"
        by_day = bool(rng.random() < 0.3)
        at = datetime.combine(filed, datetime.min.time())
        for item in items:
            concept, unit, (low, high), flow = FILED[item]
            rows.append(
                {
                    "ticker": TICKER,
                    "issuer_cik": "0000000001",
                    "line_item": item,
                    "concept": concept,
                    "unit": unit,
                    "period_start": end - timedelta(days=days - 1) if flow else None,
                    "period_end": end,
                    "form": form,
                    "accession_number": number,
                    "filing_date": filed,
                    "known_at": at + (timedelta(days=1) if by_day else timedelta(hours=16.5)),
                    "known_at_basis": "filing_date" if by_day else "acceptance",
                    "value": float(rng.uniform(low, high)),
                    "source": "edgar",
                }
            )

    for i, quarter in enumerate(ends):
        end = quarter - timedelta(days=int(rng.integers(0, 7)))
        filed = quarter + timedelta(days=int(rng.integers(20, 60)))
        # one filing in four holds only a line no figure reads
        items = ["research_development", "inventory"] if i % 4 == 2 else list(FILED)
        file([k for k in items if rng.random() < 0.85], end, 91, filed, "10-Q")
        if i % 4 == 3:
            file([k for k in FILED if FILED[k][3]], end, 364, filed + timedelta(days=9), "10-K")
        # from the start of the year to the exact day, so quarters follow from it
        year = date(quarter.year, 1, 1)
        so_far = [k for k in FILED if FILED[k][3] and rng.random() < 0.7]
        file(so_far, quarter, (quarter - year).days + 1, filed + timedelta(days=3), "10-Q")
        if i >= 4 and rng.random() < 0.6:  # last year's quarter, restated
            old = rows[int(rng.integers(0, len(rows)))]
            rows.append(
                {
                    **old,
                    "accession_number": f"0000000001-{len(rows):08d}",
                    "filing_date": filed + timedelta(days=30),
                    "known_at": datetime.combine(filed, datetime.min.time())
                    + timedelta(days=30, hours=11),
                    "known_at_basis": "acceptance",
                    "value": old["value"] * 0.5,
                }
            )
    lake.upsert_filed_facts(pd.DataFrame(rows))
    found = with_worked_out_quarters(lake.get_filed_facts([TICKER]))
    assert found["worked_out"].sum() > 10, "some quarters must be worked out"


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


def _assert_equal_at_every_bar(lake: Any, frame: pd.DataFrame, every: Interval) -> None:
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


@pytest.mark.parametrize("interval", ["1d", "1h"])
@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_a_figure_gives_the_backtests_value_at_every_bar(
    lake: Any, seed: int, interval: str
) -> None:
    every = Interval.parse(interval)
    _assert_equal_at_every_bar(lake, _company(lake, seed, every), every)


@pytest.mark.parametrize("interval", ["1d", "1h"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_figures_as_filed_give_the_backtests_value_too(lake: Any, seed: int, interval: str) -> None:
    """A backtest reads the SEC's figures before the vendor's
    (REQ-LEAD-HIST-12), so a block shows those."""
    every = Interval.parse(interval)
    frame = _company(lake, seed, every)
    vendor = CompanyFigures(CompanyReports.read(lake, TICKER), every)
    _filings(lake, seed)
    _assert_equal_at_every_bar(lake, frame, every)
    bars = _name_bars(lake, frame)
    roe = FundamentalIndicator(id="roe", kind="roe")
    before = measure_series(roe, bars, WINDOW, company=vendor).current
    filed = CompanyFigures(CompanyReports.read(lake, TICKER), every)
    after = measure_series(roe, bars, WINDOW, company=filed).current
    assert not np.array_equal(before, after, equal_nan=True), "the filings must matter"


def test_a_company_only_the_sec_knows_has_figures(lake: Any) -> None:
    frame = _company(lake, 1)
    for table in TABLES:
        lake.con.execute(f"DELETE FROM {table}_versions")
        lake.con.execute(f"DELETE FROM {table}")
    _filings(lake, 1)
    _assert_equal_at_every_bar(lake, frame, DAY)


def test_a_company_that_reports_in_euros_keeps_the_vendors_figures(lake: Any) -> None:
    """The SEC's dollar figures are a translation for it."""
    frame = _company(lake, 2)
    for table in TABLES:
        for name in (table, f"{table}_versions"):
            lake.con.execute(f"UPDATE {name} SET currency = 'EUR'")
    before = CompanyFigures(CompanyReports.read(lake, TICKER), DAY)
    _filings(lake, 2)
    _assert_equal_at_every_bar(lake, frame, DAY)
    bars = _name_bars(lake, frame)
    after = CompanyFigures(CompanyReports.read(lake, TICKER), DAY)
    for kind in FUNDAMENTAL_KINDS:
        ind = FundamentalIndicator(id=kind, kind=kind)  # type: ignore[arg-type]
        np.testing.assert_array_equal(
            measure_series(ind, bars, WINDOW, company=before).current,
            measure_series(ind, bars, WINDOW, company=after).current,
        )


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
    restated = CompanyReports.read(lake, TICKER)
    assert restated.fingerprint != reports.fingerprint
    _filings(lake, 6)
    filed = CompanyReports.read(lake, TICKER)
    assert filed.fingerprint != restated.fingerprint
    assert pickle.loads(pickle.dumps(filed)).fingerprint == filed.fingerprint
    lake.con.execute(
        "UPDATE filed_fact_versions SET value = value + 1 WHERE line_item = 'net_income'"
    )
    assert CompanyReports.read(lake, TICKER).fingerprint != filed.fingerprint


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
def test_later_filings_never_change_an_earlier_figure(lake: Any, kind: str) -> None:
    """The same for the figures as filed with the SEC (REQ-LEAD-HIST-12)."""
    bars = _name_bars(lake, _company(lake, 8))
    _filings(lake, 8)
    cut_at = 260
    after = pd.Timestamp(bars.timestamps[cut_at - 1]).to_pydatetime() + timedelta(days=1)
    ind = FundamentalIndicator(id="m", kind=kind)  # type: ignore[arg-type]

    def series() -> Any:
        company = CompanyFigures(CompanyReports.read(lake, TICKER), DAY)
        return measure_series(ind, bars.upto(cut_at), WINDOW, company=company)

    full = series()
    assert np.isfinite(full.current).sum() > 50
    later = lake.con.execute(
        "SELECT count(*) FROM filed_fact_versions WHERE known_at > ?", [after]
    ).fetchone()
    assert later[0] > 0
    lake.con.execute("UPDATE filed_fact_versions SET value = 1e6 WHERE known_at > ?", [after])
    scrambled = series()
    np.testing.assert_array_equal(full.current, scrambled.current)
    np.testing.assert_array_equal(full.previous, scrambled.previous)
    lake.con.execute("DELETE FROM filed_fact_versions WHERE known_at > ?", [after])
    np.testing.assert_array_equal(full.current, series().current)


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


@pytest.mark.parametrize(("seed", "filed"), [(11, False), (12, False), (11, True)])
def test_a_run_scores_the_same_with_and_without_the_whole_series(
    lake: Any, seed: int, filed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _company(lake, seed)
    if filed:
        _filings(lake, seed)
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

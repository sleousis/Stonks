"""Market and event context of the ``investments_swing`` strategy: the
regime, sector leaders, sectors, insider buyers and upcoming earnings, each
read point in time and failing soft (docs/strategies/investments-swing.md)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies._common import LakeBarCaches
from stonks.strategies.examples._swing_context import (
    SECTOR_ETFS,
    Regime,
    context_tickers,
    earnings_soon,
    insider_buyers,
    market_regime,
    sector_leaders,
    ticker_sectors,
)

DATES = pd.bdate_range("2024-01-01", "2025-06-30")
AS_OF = date(2025, 6, 30)  # a Monday, the last bar
N = len(DATES)
UNIVERSE = [f"U{i}.US" for i in range(10)]


def _frame(ticker: str, closes: np.ndarray, dates: pd.DatetimeIndex = DATES) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": [d.date() for d in dates],
            "open": closes,
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "adj_close": closes,
            "volume": 1_000_000,
        }
    )


def _trend(daily: float, n: int = N) -> np.ndarray:
    return 100.0 * np.exp(daily * np.arange(n))


def _breadth_series(n_up: int) -> dict[str, np.ndarray]:
    """``n_up`` of the 10 universe names rise (close above their 50 day
    EMA), the rest fall."""
    return {t: _trend(0.002 if i < n_up else -0.002) for i, t in enumerate(UNIVERSE)}


def _lake(tmp_path, series: dict[str, np.ndarray]) -> DuckDBLake:
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    if series:
        lake.upsert_prices(pd.concat([_frame(t, c) for t, c in series.items()], ignore_index=True))
    return lake


@pytest.fixture
def make_lake(tmp_path):
    made: list[DuckDBLake] = []

    def make(series: dict[str, np.ndarray]) -> DuckDBLake:
        path = tmp_path / f"l{len(made)}"
        path.mkdir()
        lake = _lake(path, series)
        made.append(lake)
        return lake

    yield make
    for lake in made:
        lake.close()


def _regime(lake, **kw) -> Regime:
    kw.setdefault("vix_ticker", "")
    return market_regime(lake, AS_OF, UNIVERSE, **kw)


# ---- market regime -------------------------------------------------------------


def test_uptrend_when_index_above_200_and_breadth_high(make_lake):
    lake = make_lake({"SPY.US": _trend(0.001), **_breadth_series(7)})
    r = _regime(lake)
    assert r.name == "uptrend"
    assert (r.breakout_mult, r.rebound_mult) == (1.0, 1.0)
    assert r.breadth == pytest.approx(0.7)
    assert r.index_above_200 is True
    assert r.vix is None


def test_correction_when_index_below_200_and_breadth_low(make_lake):
    lake = make_lake({"SPY.US": _trend(-0.001), **_breadth_series(3)})
    r = _regime(lake)
    assert r.name == "correction"
    assert (r.breakout_mult, r.rebound_mult) == (0.0, 0.5)
    assert r.index_above_200 is False
    assert r.breadth == pytest.approx(0.3)


@pytest.mark.parametrize(
    ("index_daily", "n_up"),
    [(0.001, 5), (-0.001, 5), (0.001, 3), (-0.001, 7)],
)
def test_everything_else_is_mixed(make_lake, index_daily, n_up):
    lake = make_lake({"SPY.US": _trend(index_daily), **_breadth_series(n_up)})
    r = _regime(lake)
    assert r.name == "mixed"
    assert (r.breakout_mult, r.rebound_mult) == (0.5, 1.0)


def test_breadth_thresholds_are_parameters(make_lake):
    lake = make_lake({"SPY.US": _trend(0.001), **_breadth_series(5)})
    assert _regime(lake, breadth_high=0.5).name == "uptrend"


def test_vix_above_stress_halves_both_multipliers(make_lake):
    vix = np.full(N, 20.0)
    vix[-1] = 35.0
    lake = make_lake({"SPY.US": _trend(0.001), "VIX.INDX": vix, **_breadth_series(7)})
    r = market_regime(lake, AS_OF, UNIVERSE)
    assert r.name == "uptrend"
    assert (r.breakout_mult, r.rebound_mult) == (0.5, 0.5)
    assert r.vix == pytest.approx(35.0)
    calm = market_regime(lake, AS_OF - timedelta(days=3), UNIVERSE)  # the Friday before
    assert calm.vix == pytest.approx(20.0)
    assert (calm.breakout_mult, calm.rebound_mult) == (1.0, 1.0)


def test_missing_index_is_mixed(make_lake):
    lake = make_lake(_breadth_series(9))
    r = _regime(lake)
    assert r.name == "mixed"
    assert r.index_above_200 is None
    assert (r.breakout_mult, r.rebound_mult) == (0.5, 1.0)


def test_short_or_stale_index_is_mixed(make_lake):
    stale = DATES[:-30]
    lake = make_lake(_breadth_series(9))
    lake.upsert_prices(_frame("SPY.US", _trend(0.001, len(stale)), stale))
    lake.upsert_prices(_frame("QQQ.US", _trend(0.001, 100), DATES[-100:]))
    assert _regime(lake).index_above_200 is None
    assert _regime(lake, index_ticker="QQQ.US").index_above_200 is None


def test_empty_index_ticker_decides_on_breadth_alone(make_lake):
    lake = make_lake(_breadth_series(8))
    r = _regime(lake, index_ticker="")
    assert r.name == "uptrend"
    assert r.index_above_200 is None
    lake2 = make_lake(_breadth_series(2))
    assert _regime(lake2, index_ticker="").name == "correction"


def test_breadth_skips_names_without_enough_fresh_bars(make_lake):
    series = _breadth_series(6)
    lake = make_lake({"SPY.US": _trend(0.001), **series})
    # a name with 20 bars and a name that stopped trading do not count
    lake.upsert_prices(_frame("NEW.US", _trend(0.01, 20), DATES[-20:]))
    lake.upsert_prices(_frame("DEAD.US", _trend(0.01, N - 40), DATES[: N - 40]))
    r = market_regime(lake, AS_OF, [*UNIVERSE, "NEW.US", "DEAD.US"], vix_ticker="")
    assert r.breadth == pytest.approx(0.6)
    assert r.name == "uptrend"


def test_no_breadth_is_mixed(make_lake):
    lake = make_lake({"SPY.US": _trend(0.001)})
    r = market_regime(lake, AS_OF, [], vix_ticker="")
    assert r.breadth is None
    assert r.name == "mixed"


def test_regime_never_sees_bars_after_as_of(make_lake):
    # the index is above its average until the as-of day, then crashes
    closes = _trend(0.001)
    cut = int(np.searchsorted(DATES, pd.Timestamp(AS_OF - timedelta(days=30))))
    closes[cut + 1 :] *= 0.5
    lake = make_lake({"SPY.US": closes, **_breadth_series(8)})
    day = DATES[cut].date()
    stamp = datetime.combine(day, datetime.min.time())
    view = PitSession(lake).at(stamp, decision_interval=Interval.DAY_1)
    assert market_regime(view, stamp, UNIVERSE, vix_ticker="").index_above_200 is True
    assert market_regime(lake, day, UNIVERSE, vix_ticker="").index_above_200 is True
    assert _regime(lake).index_above_200 is False


def _count_bar_reads(monkeypatch, lake) -> list[str]:
    reads: list[str] = []
    real = lake.get_bars

    def counted(ticker, *args, **kwargs):
        reads.append(ticker)
        return real(ticker, *args, **kwargs)

    monkeypatch.setattr(lake, "get_bars", counted)
    return reads


def test_regime_and_sector_leaders_reuse_the_callers_bar_caches(make_lake, monkeypatch):
    # an empty LakeBarCaches is falsy (it has __len__): it must still be used,
    # or every call reloads every series from the lake
    lake = make_lake({"SPY.US": _trend(0.001), **_breadth_series(7), **_etf_series(["XLE.US"])})
    reads = _count_bar_reads(monkeypatch, lake)
    caches = LakeBarCaches()
    for day in (AS_OF - timedelta(days=3), AS_OF):
        market_regime(lake, day, UNIVERSE, vix_ticker="", bar_caches=caches)
        sector_leaders(lake, day, bar_caches=caches)
    assert sorted(reads) == sorted(set(reads))
    view = PitSession(lake).at(datetime(2025, 6, 27), decision_interval=Interval.DAY_1)
    reads.clear()
    market_regime(view, datetime(2025, 6, 27), UNIVERSE, vix_ticker="", bar_caches=caches)
    market_regime(view, datetime(2025, 6, 26), UNIVERSE, vix_ticker="", bar_caches=caches)
    assert sorted(reads) == sorted(set(reads))


def test_regime_fails_soft_on_a_lake_without_readers():
    r = market_regime(object(), AS_OF, UNIVERSE)
    assert r.name == "mixed"
    assert r.breadth is None and r.vix is None and r.index_above_200 is None


# ---- sector leaders --------------------------------------------------------------


def _etf_series(order: list[str]) -> dict[str, np.ndarray]:
    """Every sector ETF; the first names in ``order`` rise fastest over the
    last week."""
    etfs = sorted(set(SECTOR_ETFS.values()))
    out = {}
    for etf in etfs:
        closes = np.full(N, 50.0)
        rank = order.index(etf) if etf in order else len(order)
        closes[-6:] = 50.0 * np.linspace(1.0, 1.0 + 0.05 - 0.004 * rank, 6)
        out[etf] = closes
    return out


def test_sector_etfs_cover_the_eleven_spdr_funds():
    assert sorted(set(SECTOR_ETFS.values())) == sorted(
        f"{t}.US"
        for t in ("XLK", "XLV", "XLF", "XLY", "XLP", "XLE", "XLI", "XLB", "XLU", "XLRE", "XLC")
    )
    # the lake's EODHD sector names
    for name in (
        "Technology",
        "Healthcare",
        "Financial Services",
        "Consumer Cyclical",
        "Consumer Defensive",
        "Energy",
        "Industrials",
        "Basic Materials",
        "Utilities",
        "Real Estate",
        "Communication Services",
    ):
        assert name in SECTOR_ETFS


def test_sector_leaders_are_the_top_etfs_over_the_lookback(make_lake):
    lake = make_lake(_etf_series(["XLE.US", "XLK.US", "XLU.US"]))
    leaders = sector_leaders(lake, AS_OF)
    assert {"Energy", "Technology", "Utilities"} <= leaders
    assert "Healthcare" not in leaders
    assert {SECTOR_ETFS[s] for s in leaders} == {"XLE.US", "XLK.US", "XLU.US"}
    assert {SECTOR_ETFS[s] for s in sector_leaders(lake, AS_OF, top=1)} == {"XLE.US"}


def test_sector_leaders_ignore_bars_after_as_of(make_lake):
    lake = make_lake(_etf_series(["XLE.US", "XLK.US", "XLU.US"]))
    # on the Friday ten days earlier only XLV had rallied; the others rally
    # (and XLV falls back) after it
    before = AS_OF - timedelta(days=10)
    xlv = np.full(N, 50.0)
    xlv[-19:-6] = 50.0 * np.linspace(1.0, 1.2, 13)
    lake.upsert_prices(_frame("XLV.US", xlv))
    assert "XLV.US" not in {SECTOR_ETFS[s] for s in sector_leaders(lake, AS_OF)}
    got = sector_leaders(lake, before, top=1)
    assert {SECTOR_ETFS[s] for s in got} == {"XLV.US"}


def test_sector_leaders_empty_without_data(make_lake):
    assert sector_leaders(make_lake({}), AS_OF) == set()
    assert sector_leaders(object(), AS_OF) == set()
    # too few ETFs with data to pick a top three from
    lake = make_lake({"XLK.US": _trend(0.001), "XLE.US": _trend(0.002)})
    assert sector_leaders(lake, AS_OF) == set()


# ---- sectors ---------------------------------------------------------------------


def test_ticker_sectors_reads_the_label_known_on_as_of(make_lake):
    lake = make_lake({})
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "A.US", "asset_class": "equity", "sector": "Technology"}]),
        known_at=datetime(2024, 1, 1),
    )
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "A.US", "asset_class": "equity", "sector": "Healthcare"}]),
        known_at=datetime(2025, 3, 1),
    )
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "B.US", "asset_class": "equity", "gic_sector": "Energy"}]),
        known_at=datetime(2024, 1, 1),
    )
    assert ticker_sectors(lake, ["A.US", "B.US", "C.US"], date(2025, 1, 2)) == {
        "A.US": "Technology",
        "B.US": "Energy",
    }
    assert ticker_sectors(lake, ["A.US"], date(2025, 6, 2)) == {"A.US": "Healthcare"}
    stamp = datetime(2025, 1, 2)
    view = PitSession(lake).at(stamp, decision_interval=Interval.DAY_1)
    assert ticker_sectors(view, ["A.US"], stamp) == {"A.US": "Technology"}


def test_ticker_sectors_with_only_empty_versions_use_the_static_label(make_lake):
    lake = make_lake({})
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "E.US", "asset_class": "equity", "sector": ""}]),
        known_at=datetime(2024, 1, 1),
    )

    class Static:
        def __init__(self, inner):
            self._inner = inner

        def instrument_sector_versions(self, names):
            return self._inner.instrument_sector_versions(names)

        def instrument_sectors(self, names):
            return pd.DataFrame([{"id": "E.US", "sector": "Energy", "gic_sector": None}])

    assert ticker_sectors(Static(lake), ["E.US"], date(2025, 1, 2)) == {"E.US": "Energy"}


def test_ticker_sectors_read_the_lake_once_per_session(make_lake):
    """A backtest asks for the sectors on every decision: the views of one
    run read the label tables once and still answer each day point in time
    (the playbook speed budget, docs/strategies/investments-swing.md)."""
    lake = make_lake({})
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "A.US", "asset_class": "equity", "sector": "Technology"}]),
        known_at=datetime(2024, 1, 1),
    )
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": "A.US", "asset_class": "equity", "sector": "Healthcare"}]),
        known_at=datetime(2025, 3, 1),
    )
    reads: list[str] = []

    class Counting:
        def __init__(self, inner):
            self._inner = inner

        def instrument_sector_versions(self, names):
            reads.append("versions")
            return self._inner.instrument_sector_versions(names)

        def instrument_sectors(self, names):
            reads.append("static")
            return pd.DataFrame([{"id": "S.US", "sector": "Energy", "gic_sector": None}])

    session = PitSession(Counting(lake))
    days = [datetime(2025, 1, 2), datetime(2025, 2, 28), datetime(2025, 3, 1), datetime(2025, 6, 2)]
    got = [ticker_sectors(session.at(d), ["A.US", "S.US"], d) for d in days]
    assert got == [
        {"A.US": "Technology", "S.US": "Energy"},
        {"A.US": "Technology", "S.US": "Energy"},
        {"A.US": "Healthcare", "S.US": "Energy"},
        {"A.US": "Healthcare", "S.US": "Energy"},
    ]
    assert reads == ["versions", "static"]
    # a raw lake is never cached: rows written later are seen
    raw = Counting(lake)
    ticker_sectors(raw, ["A.US"], date(2025, 6, 2))
    ticker_sectors(raw, ["A.US"], date(2025, 6, 2))
    assert reads.count("versions") == 3


def test_ticker_sectors_fail_soft():
    assert ticker_sectors(object(), ["A.US"], AS_OF) == {}
    assert ticker_sectors(object(), [], AS_OF) == {}


# ---- insider buyers -----------------------------------------------------------------


def _trade(ticker, day, code, owner, known=None, filed=None, cik=None):
    return {
        "ticker": ticker,
        "transaction_date": day,
        "filing_date": filed or day,
        "owner_name": owner,
        "owner_cik": cik,
        "owner_relation": "officer",
        "owner_title": None,
        "transaction_code": code,
        "acquired_disposed": "A" if code == "P" else "D",
        "post_transaction_amount": None,
        "shares": 1.0,
        "price": 10.0,
        "value": 10.0,
        "sec_link": f"{ticker}{day}{code}{owner}{known}",
        "known_at": known,
    }


@pytest.fixture
def insider_lake(make_lake):
    lake = make_lake({})
    rows = [
        # two insiders bought A, one of them twice
        _trade("A.US", date(2025, 5, 1), "P", "Ann", known=datetime(2025, 5, 2, 21)),
        _trade("A.US", date(2025, 6, 2), "P", "Ann", known=datetime(2025, 6, 3, 21)),
        _trade("A.US", date(2025, 6, 2), "P", "Bob", known=datetime(2025, 6, 4, 21)),
        # sales and grants do not count
        _trade("A.US", date(2025, 6, 2), "S", "Cy", known=datetime(2025, 6, 4, 21)),
        _trade("A.US", date(2025, 6, 2), "A", "Di", known=datetime(2025, 6, 4, 21)),
        # B: a purchase filed after the decision, and one too old
        _trade("B.US", date(2025, 6, 27), "P", "Ed", known=datetime(2025, 7, 1, 13)),
        _trade("B.US", date(2025, 1, 2), "P", "Fay", known=datetime(2025, 1, 3, 21)),
        # C: a vendor row with no acceptance time counts from the day after filing
        _trade("C.US", date(2025, 6, 26), "P", "Gil", filed=date(2025, 6, 27)),
        _trade("C.US", date(2025, 6, 29), "P", "Hal", filed=date(2025, 6, 30)),
    ]
    frame = pd.DataFrame(rows)
    frame["known_at"] = pd.to_datetime(frame["known_at"])
    lake.upsert_insider_transactions(frame)
    return lake


def test_insider_buyers_counts_distinct_open_market_buyers(insider_lake):
    got = insider_buyers(insider_lake, ["A.US", "B.US", "C.US", "D.US"], AS_OF)
    assert got == {"A.US": 2, "C.US": 1}


def test_insider_buyers_window_and_cutoff(insider_lake):
    # 27 days back from the close of June 30 sees Bob's filing of June 4,
    # not Ann's of June 3; 20 days sees neither
    assert insider_buyers(insider_lake, ["A.US"], AS_OF, days=27) == {"A.US": 1}
    assert insider_buyers(insider_lake, ["A.US"], AS_OF, days=20) == {}
    assert insider_buyers(insider_lake, ["A.US"], AS_OF, days=28) == {"A.US": 2}
    # before Bob's Form 4 was accepted only Ann counts
    assert insider_buyers(insider_lake, ["A.US"], date(2025, 6, 3)) == {"A.US": 1}
    # the next day both, and B's late filing once it is accepted
    later = insider_buyers(insider_lake, ["A.US", "B.US"], date(2025, 7, 1))
    assert later == {"A.US": 2, "B.US": 1}


def test_insider_buyers_through_a_point_in_time_view(insider_lake):
    stamp = datetime.combine(AS_OF, datetime.min.time())
    view = PitSession(insider_lake).at(stamp, decision_interval=Interval.DAY_1)
    assert insider_buyers(view, ["A.US", "B.US", "C.US"], stamp) == {"A.US": 2, "C.US": 1}


def test_insider_buyers_fail_soft():
    assert insider_buyers(object(), ["A.US"], AS_OF) == {}

    class Broken:
        def get_insider_transactions(self, ticker):
            raise RuntimeError("no table")

    assert insider_buyers(Broken(), ["A.US"], AS_OF) == {}


# ---- earnings soon -----------------------------------------------------------------


def _report(ticker: str, day: date, timing: str | None = "before", actual=None) -> dict:
    return {
        "ticker": ticker,
        "period_end": day - timedelta(days=30),
        "report_date": day,
        "before_after_market": timing,
        "currency": "USD",
        "eps_estimate": 1.0,
        "eps_actual": actual,
        "eps_difference": None,
        "surprise_percent": None,
        "source": "t",
        "updated_at": datetime(2026, 1, 1),
    }


@pytest.fixture
def earnings_lake(make_lake):
    lake = make_lake({})
    rows = [
        _report("TUE.US", date(2025, 7, 1)),  # next session
        _report("THU.US", date(2025, 7, 3), "after"),  # third session
        _report("FRI.US", date(2025, 7, 4)),  # fourth weekday: outside
        _report("TODAY.US", date(2025, 6, 30), "after", actual=1.1),  # after the decision
        _report("OPEN.US", date(2025, 6, 30), "before", actual=1.1),  # priced in
        _report("NOON.US", date(2025, 6, 30), "during", actual=1.1),  # priced in
        _report("UNSURE.US", date(2025, 6, 30), None),  # timing unknown: assume after
        _report("PAST.US", date(2025, 6, 20), actual=1.1),
    ]
    frame = pd.DataFrame(rows)
    lake.con.register("_e", frame)
    lake.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    lake.con.unregister("_e")
    return lake


ALL = [
    "TUE.US",
    "THU.US",
    "FRI.US",
    "TODAY.US",
    "OPEN.US",
    "NOON.US",
    "UNSURE.US",
    "PAST.US",
    "NONE.US",
]
SOON = {"TUE.US", "THU.US", "TODAY.US", "UNSURE.US"}


def test_earnings_soon_flags_reports_in_the_next_sessions(earnings_lake):
    """A report after the decision's close (or at an unknown time) on the
    decision day lands before the next open fill, so it counts too."""
    assert earnings_soon(earnings_lake, ALL, AS_OF) == SOON
    assert earnings_soon(earnings_lake, ALL, AS_OF, sessions=1) == {
        "TUE.US",
        "TODAY.US",
        "UNSURE.US",
    }
    assert earnings_soon(earnings_lake, ALL, AS_OF, sessions=4) == SOON | {"FRI.US"}
    assert earnings_soon(earnings_lake, ["THU.US"], AS_OF) == {"THU.US"}


def test_earnings_soon_from_a_weekend_counts_from_monday(earnings_lake):
    saturday = date(2025, 6, 28)
    assert earnings_soon(earnings_lake, ALL, saturday) == {
        "TODAY.US",
        "OPEN.US",
        "NOON.US",
        "UNSURE.US",
        "TUE.US",
    }


def test_earnings_soon_through_a_point_in_time_view(earnings_lake):
    stamp = datetime.combine(AS_OF, datetime.min.time())
    view = PitSession(earnings_lake).at(stamp, decision_interval=Interval.DAY_1)
    assert earnings_soon(view, ALL, stamp) == SOON


def test_earnings_soon_fail_soft(make_lake):
    assert earnings_soon(object(), ALL, AS_OF) == set()
    assert earnings_soon(make_lake({}), ALL, AS_OF) == set()
    assert earnings_soon(make_lake({}), [], AS_OF) == set()


# ---- data tickers --------------------------------------------------------------------


def test_context_tickers_lists_index_vix_and_sector_etfs():
    got = context_tickers("SPY.US", "VIX.INDX")
    assert got[:2] == ("SPY.US", "VIX.INDX")
    assert set(got[2:]) == set(SECTOR_ETFS.values())
    assert len(got) == 13
    assert "VIX.INDX" not in context_tickers("SPY.US", "")
    assert context_tickers("", "")[0] == "XLB.US"


def test_breadth_ema_is_pandas_ewm_bit_for_bit():
    """The breadth runs one EMA per name each day; done on all names at
    once it must give pandas' ``ewm(span, adjust=False)`` last values
    exactly, gaps, flat stretches and shorter series included."""
    from stonks.strategies.examples._swing_context import _ema_last

    rng = np.random.default_rng(3)
    rows, n = 60, 250
    x = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, (rows, n)), axis=1))
    x[rng.random((rows, n)) < 0.02] = np.nan
    x[rng.random((rows, n)) < 0.02] = 100.0
    lengths = rng.integers(1, n + 1, rows)
    series = [x[r, n - lengths[r] :] for r in range(rows)]
    got = _ema_last(series, 50)
    for r, values in enumerate(series):
        expected = pd.Series(values).ewm(span=50, adjust=False).mean().iloc[-1]
        assert np.array_equal([got[r]], [expected], equal_nan=True), r
    assert len(_ema_last([], 50)) == 0

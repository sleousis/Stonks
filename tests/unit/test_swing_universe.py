"""Universe eligibility of the ``investments_swing`` playbook engine
(design section 4.3; R-1769-1, R-4128-1, R-4128-2, R-4128-3, R-4128-7,
R-1160-1, R-326-1, R-4128-4 idea gate, R-2776-1)."""

from __future__ import annotations

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_universe import eligibility
from tests.unit._swing_lake import AS_OF, DATES, N, frame, lake_factory, trend


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _profile(lake, rows):
    lake.upsert_instrument_profile(pd.DataFrame(rows), known_at=datetime(2024, 1, 1))


def _common(ticker, **over):
    row = {
        "id": ticker,
        "asset_class": "equity",
        "security_type": "common_stock",
        "updated_at": datetime(2024, 1, 1),
    }
    row.update(over)
    return row


def _with(lake, ticker, closes, volume=1_000_000):
    lake.upsert_prices(frame(ticker, closes, volume=volume))


def test_gates_off_means_eligible_without_checks(make_lake):
    lake = make_lake({"A.US": np.full(N, 2.0)})
    got = eligibility(lake, ["A.US"], AS_OF, {"universe_gates": False})
    assert got["A.US"].ok is True and got["A.US"].checks == {}


def test_price_volume_and_dollar_volume(make_lake):
    lake = make_lake({})
    _with(lake, "OK.US", trend(0.001, start=50.0), 200_000)
    _with(lake, "CHEAP.US", np.full(N, 4.0), 5_000_000)  # under $5 (R-4128-1)
    _with(lake, "THIN.US", np.full(N, 50.0), 50_000)  # under 100k shares
    _with(lake, "SMALL.US", np.full(N, 10.0), 200_000)  # $2m turnover
    names = ["OK.US", "CHEAP.US", "THIN.US", "SMALL.US"]
    _profile(lake, [_common(t) for t in names])
    got = eligibility(lake, names, AS_OF, {})
    assert got["OK.US"].ok
    assert got["CHEAP.US"].checks["price"].state == "fail" and not got["CHEAP.US"].ok
    assert got["THIN.US"].checks["volume"].state == "fail"
    assert got["SMALL.US"].checks["dollar_volume"].state == "fail"


def test_missing_hard_facts_never_earn_a_pass(make_lake):
    """R-1330-1: an unknown security type blocks the entry and the
    name is watch only with "evidence incomplete"."""
    lake = make_lake({})
    _with(lake, "NOPROF.US", trend(0.001, start=50.0), 200_000)
    got = eligibility(lake, ["NOPROF.US"], AS_OF, {})["NOPROF.US"]
    assert got.checks["security_type"].state == "unavailable"
    assert not got.ok and got.evidence["status"] == "evidence incomplete"


def test_the_exchange_is_used_only_once_the_profile_was_known(make_lake):
    """C7, P12: today's exchange is not a fact about a past day."""
    lake = make_lake({"P.US": trend(0.001, start=50.0)})
    row = _common("P.US", exchange="PINK", updated_at=datetime(2026, 1, 1))
    _profile(lake, [row])
    got = eligibility(lake, ["P.US"], AS_OF, {})["P.US"]
    assert got.checks["otc"].state == "unavailable" and got.ok


def test_otc_and_security_type(make_lake):
    lake = make_lake({"P.US": trend(0.001, start=50.0), "F.US": trend(0.001, start=50.0)})
    _profile(
        lake,
        [
            {
                "id": "P.US",
                "asset_class": "equity",
                "exchange": "PINK",
                "security_type": "common_stock",
                "updated_at": datetime(2024, 1, 1),
            },
            {
                "id": "F.US",
                "asset_class": "equity",
                "exchange": "NYSE ARCA",
                "security_type": "etf",
                "updated_at": datetime(2024, 1, 1),
            },
        ],
    )
    got = eligibility(lake, ["P.US", "F.US"], AS_OF, {})
    assert got["P.US"].checks["otc"].state == "fail" and not got["P.US"].ok
    assert got["F.US"].checks["security_type"].state == "fail" and not got["F.US"].ok
    assert got["F.US"].checks["otc"].state == "pass"


def test_european_venues_and_turnover(make_lake):
    lake = make_lake({})
    # London in pence: 300p x 1m shares = GBP 3m (passes 2.5m)
    _with(lake, "L.LSE", np.full(N, 300.0), 1_000_000)
    # Paris in EUR: 10 x 200k = EUR 2m (fails 3m)
    _with(lake, "P.PA", np.full(N, 10.0), 200_000)
    # Zurich: outside the five venues (R-1160-1)
    _with(lake, "Z.SW", np.full(N, 100.0), 1_000_000)
    # Amsterdam line quoted in USD: needs an FX rate
    _with(lake, "U.AS", np.full(N, 50.0), 100_000)
    _profile(
        lake,
        [
            _common("L.LSE", currency="GBX"),
            _common("P.PA", currency="EUR"),
            _common("U.AS", currency="USD"),
        ],
    )
    names = ["L.LSE", "P.PA", "Z.SW", "U.AS"]
    got = eligibility(lake, names, AS_OF, {})
    assert got["L.LSE"].checks["eu_turnover"].state == "pass"
    assert got["L.LSE"].checks["eu_turnover"].value == pytest.approx(3e6)
    assert got["P.PA"].checks["eu_turnover"].state == "fail"
    assert got["Z.SW"].checks["venue"].state == "fail" and not got["Z.SW"].ok
    # no FX rate: unavailable, and missing turnover never earns a pass
    assert got["U.AS"].checks["eu_turnover"].state == "unavailable" and not got["U.AS"].ok
    # an FX rate known after the decision is not used (P12)
    later = pd.DataFrame(
        [
            {
                "base_currency": "USD",
                "quote_currency": "EUR",
                "observation_date": date(2025, 7, 2),
                "rate": 0.9,
                "source": "t",
            }
        ]
    )
    lake.upsert_fx_rates(later)
    assert eligibility(lake, ["U.AS"], AS_OF, {})["U.AS"].checks["eu_turnover"].state == (
        "unavailable"
    )
    lake.upsert_fx_rates(later.assign(observation_date=date(2025, 6, 27), rate=0.5))
    check = eligibility(lake, ["U.AS"], AS_OF, {})["U.AS"].checks["eu_turnover"]
    assert check.state == "fail" and check.value == pytest.approx(50 * 100_000 * 0.5)


def test_inherited_history_fails_r_4128_7(make_lake):
    lake = make_lake({"M.US": trend(0.001, start=50.0), "OLD.US": trend(0.001, start=50.0)})
    _profile(
        lake,
        [
            _common("M.US", ipo_date=date(2025, 3, 3)),
            _common("OLD.US", ipo_date=date(1999, 1, 4)),
        ],
    )
    got = eligibility(lake, ["M.US", "OLD.US"], AS_OF, {})
    assert got["M.US"].checks["history"].state == "fail" and not got["M.US"].ok
    assert got["OLD.US"].checks["history"].state == "pass"


def test_index_member_is_point_in_time_evidence(make_lake):
    lake = make_lake({"A.US": trend(0.001, start=50.0), "B.US": trend(0.001, start=50.0)})
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": "sp500", "ticker": "A.US", "start_date": date(2020, 1, 1)},
                {"universe_id": "sp500", "ticker": "B.US", "start_date": date(2025, 7, 1)},
            ]
        )
    )
    got = eligibility(lake, ["A.US", "B.US"], AS_OF, {})
    assert got["A.US"].evidence["index_member"] is True
    assert got["B.US"].evidence["index_member"] is False  # added after the decision


def test_idea_gate_and_trend_evidence(make_lake):
    lake = make_lake({"SPY.US": trend(0.0002), "A.US": trend(0.002, start=50.0)})
    ev = eligibility(lake, ["A.US"], AS_OF, {})["A.US"].evidence
    assert ev["idea_gate"] is True
    assert ev["above_ema200"] is True
    assert ev["basics_2776"] is True


def test_no_bar_after_the_decision_is_used(make_lake):
    full = make_lake({"A.US": trend(0.001, start=50.0)})
    cut = N - 10
    short = make_lake({})
    short.upsert_prices(frame("A.US", trend(0.001, start=50.0)[:cut], DATES[:cut]))
    day = DATES[cut - 1].date()
    a = eligibility(full, ["A.US"], day, {})["A.US"]
    b = eligibility(short, ["A.US"], day, {})["A.US"]
    assert a.checks == b.checks and a.evidence == b.evidence


def test_fails_soft():
    """Never raises; with nothing known the name is watch only (R-1330-1)."""
    got = eligibility(object(), ["A.US"], AS_OF, {})
    assert got["A.US"].ok is False
    assert got["A.US"].evidence["status"] == "evidence incomplete"


@pytest.mark.parametrize(
    "profile",
    [
        {"ipo_date": date(2025, 3, 3)},
        {"ipo_date": date(1999, 1, 4)},
        {},
        {"exchange": "PINK"},
        {"security_type": "etf"},
    ],
)
def test_the_series_gate_matches_eligibility_on_every_day(make_lake, profile):
    """eligible_series gives the per-day eligibility verdict for each bar."""
    from stonks.strategies.examples._swing_data import bar_cache, daily_bars
    from stonks.strategies.examples._swing_universe import eligible_series

    closes = np.concatenate([np.full(N - 60, 4.0), np.linspace(4.0, 9.0, 60)])
    vols = np.where(np.arange(N) % 7 == 0, 40_000, 900_000)
    lake = make_lake({})
    lake.upsert_prices(frame("X.US", closes, volume=vols))
    row = _common("X.US", **profile)
    _profile(lake, [row])
    bars = daily_bars(bar_cache(lake, None), "X.US", AS_OF, 400)
    assert bars is not None
    series = eligible_series("X.US", bars, {**row}, {})
    assert series is not None
    for i in range(len(bars) - 40, len(bars)):
        day = pd.Timestamp(bars.stamps[i]).date()
        want = eligibility(lake, ["X.US"], day, {})["X.US"].ok
        assert bool(series[i]) == want, (i, day)


def test_index_first_admits_outsiders_only_when_no_member_qualifies():
    """R-326-1, R-328-1, per setup and day."""
    from stonks.strategies.examples._swing_universe import index_first

    entries = {"IN.US": "breakout", "OUT.US": "breakout", "SOLO.US": "daily_flag"}
    kept, dropped = index_first(entries, {"IN.US"})
    assert kept == {"IN.US", "SOLO.US"} and dropped == {"OUT.US"}
    assert index_first(entries, None) == (set(entries), set())


def test_index_union_is_point_in_time(make_lake):
    from stonks.strategies.examples._swing_universe import index_union

    lake = make_lake({})
    params = {"index_first_universes": "sp500,nasdaq100"}
    assert index_union(lake, AS_OF, params) is None

    class Members:
        def members_as_of(self, index_id, day):
            assert day <= AS_OF
            return {"sp500": ["A.US"], "nasdaq100": ["B.US"]}.get(index_id, [])

    assert index_union(Members(), AS_OF, params) == {"A.US", "B.US"}


def test_prior_mean_matches_the_pandas_rolling_mean_of_prior_values():
    from stonks.strategies.examples._swing_universe import prior_mean

    rng = np.random.default_rng(3)
    x = rng.uniform(1e5, 1e7, 120)
    x[[7, 50]] = np.nan
    want = pd.Series(x).shift(1).rolling(20).mean().to_numpy()
    got = prior_mean(x, 20)
    assert np.array_equal(np.isnan(got), np.isnan(want))
    assert np.allclose(got[~np.isnan(got)], want[~np.isnan(want)], rtol=1e-12)
    assert np.isnan(prior_mean(x[:20], 20)).all()

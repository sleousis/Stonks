"""Screener should rows: sectors as of the date (REQ-UNIV-SCR-4), factor
library ids as metrics (SCR-6), technical metrics (SCR-7), the universe
rule's money filters in the base currency (SCR-9), a cache that drops a
result when the data changes (SCR-13), how fresh the data read was
(SCR-14), and why a screen matched nothing (SCR-25)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from stonks.screener import ScreenSpec, metric_ids, run_screen
from stonks.screener.cache import ScreenCache, data_stamp
from stonks.screener.data import ScreenData
from tests.fixtures.screener import END, START, seed_market, seed_path


@pytest.fixture
def market(lake):
    return seed_market(lake)


# ---- SCR-4: the sector known on the screen date ------------------------------------------


def _relabel(lake, ticker: str, versions: list[tuple[str | None, datetime]]) -> None:
    lake.con.execute("DELETE FROM instrument_sector_versions WHERE ticker = ?", [ticker])
    for sector, known_at in versions:
        lake.con.execute(
            "INSERT INTO instrument_sector_versions (ticker, sector, gic_sector, known_at)"
            " VALUES (?, ?, NULL, ?)",
            [ticker, sector, known_at],
        )


def test_sector_filter_uses_the_label_known_on_the_screen_date(market):
    # CCC was Tech until June 2024, then relabelled Energy (today's label)
    _relabel(market, "CCC.US", [("Tech", datetime(2023, 1, 1)), ("Energy", datetime(2024, 6, 1))])
    spring = run_screen(market, ScreenSpec(sectors=["Tech"]), date(2024, 3, 1))
    assert [r.ticker for r in spring.rows] == ["AAA.US", "BBB.US", "CCC.US"]
    assert spring.rows[2].sector == "Tech"
    later = run_screen(market, ScreenSpec(sectors=["Tech"]), END)
    assert [r.ticker for r in later.rows] == ["AAA.US", "BBB.US"]
    dropped = run_screen(market, ScreenSpec(exclude_sectors=["Energy"]), date(2024, 3, 1))
    assert "CCC.US" in [r.ticker for r in dropped.rows]


def test_the_first_sector_label_counts_before_it_was_seen(market):
    # versions are stamped when Stonks first saw them: the oldest label is
    # the best there is for earlier days
    _relabel(market, "CCC.US", [("Utilities", datetime(2025, 1, 1))])
    result = run_screen(market, ScreenSpec(sectors=["Utilities"]), END)
    assert [r.ticker for r in result.rows] == ["CCC.US"]


def test_a_version_without_a_sector_never_shows_the_later_label(market):
    """The style model's rule (``sector_labels``): no label was known then."""
    from stonks.factors.groups import sectors_on

    _relabel(market, "CCC.US", [(None, datetime(2023, 1, 1)), ("Energy", datetime(2024, 6, 1))])
    market.con.execute("UPDATE instruments SET sector = 'Energy' WHERE id = 'CCC.US'")
    spec = ScreenSpec(sectors=["Energy"])
    # a label counts once it is known by the close of the day
    for day, label in ((date(2024, 3, 1), {}), (date(2024, 5, 31), {"CCC.US": "Energy"})):
        assert sectors_on(market, ["CCC.US"], day) == label
        assert [r.ticker for r in run_screen(market, spec, day).rows] == list(label)


# ---- SCR-6: any library factor by its id ---------------------------------------------------


def test_any_library_factor_is_a_screen_metric_by_its_id(market):
    from stonks.factors.registry import get_factor

    spec = ScreenSpec(columns=["factor:ROC20"], filters=[{"metric": "factor:ROC20", "min": -10}])
    result = run_screen(market, spec, END)
    assert result.metrics == ["factor:ROC20"]
    expected = get_factor("ROC20").values_at(
        market, ["AAA.US", "BBB.US", "CCC.US"], datetime.combine(END, datetime.min.time())
    )
    for row in result.rows:
        assert row.values["factor:ROC20"] == pytest.approx(expected[row.ticker])


def test_an_unknown_factor_id_is_refused():
    with pytest.raises(ValidationError, match="unknown metric"):
        ScreenSpec(columns=["factor:NOPE"])


# ---- SCR-7: technical metrics ---------------------------------------------------------------


def test_technical_metrics_are_registered():
    for expected in (
        "rsi_14",
        "from_sma_20",
        "from_sma_50",
        "from_sma_200",
        "relative_volume",
        "atr_pct",
        "beta",
    ):
        assert expected in metric_ids()


def test_technical_metric_values(market):
    data = ScreenData(market, ["AAA.US", "BBB.US", "CCC.US"], END)
    rsi = data.metric("rsi_14")
    assert rsi["AAA.US"] == pytest.approx(100.0)
    assert rsi["CCC.US"] == pytest.approx(0.0)
    # a flat price has neither gains nor losses: no RSI
    assert "BBB.US" not in rsi
    sma = data.metric("from_sma_20")
    assert sma["AAA.US"] > 0 and sma["CCC.US"] < 0
    assert sma["BBB.US"] == pytest.approx(0.0)
    assert data.metric("from_sma_200")["AAA.US"] > sma["AAA.US"]
    assert data.metric("relative_volume")["BBB.US"] == pytest.approx(1.0)
    # high and low are 1% either side of a flat close: the range is 2%
    assert data.metric("atr_pct")["BBB.US"] == pytest.approx(0.02)


def test_relative_volume_compares_the_last_session_with_the_twenty_before(market):
    days = pd.bdate_range(START, END)
    volume = np.full(len(days), 100_000)
    volume[-1] = 300_000
    market.upsert_prices(
        pd.DataFrame(
            {
                "ticker": "DDD.US",
                "date": [d.date() for d in days],
                "open": 10.0,
                "high": 10.0,
                "low": 10.0,
                "close": 10.0,
                "adj_close": 10.0,
                "volume": volume,
            }
        )
    )
    assert ScreenData(market, ["DDD.US"], END).metric("relative_volume")["DDD.US"] == (
        pytest.approx(3.0)
    )


def test_a_split_is_no_surge_in_relative_volume(market):
    """Ten times the shares change hands after a ten for one split, for the
    same money. The bars before it keep the volume that traded."""
    days = pd.bdate_range(START, END)
    after = np.arange(len(days)) >= len(days) - 5
    close = np.where(after, 10.0, 100.0)
    market.upsert_prices(
        pd.DataFrame(
            {
                "ticker": "SPLIT.US",
                "date": [d.date() for d in days],
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "adj_close": 10.0,
                "volume": np.where(after, 1_000_000, 100_000),
            }
        )
    )
    held = ScreenData(market, ["SPLIT.US"], END).metric("relative_volume")
    assert held["SPLIT.US"] == pytest.approx(1.0)


def _seed_returns(lake, ticker: str, returns: np.ndarray) -> None:
    days = pd.bdate_range(end=END, periods=len(returns) + 1)
    closes = 100.0 * np.cumprod(np.concatenate([[1.0], 1.0 + returns]))
    lake.upsert_prices(
        pd.DataFrame(
            {
                "ticker": ticker,
                "date": [d.date() for d in days],
                "open": closes,
                "high": closes,
                "low": closes,
                "close": closes,
                "adj_close": closes,
                "volume": 1000,
            }
        )
    )


def test_beta_against_the_benchmark(market):
    rng = np.random.default_rng(3)
    bench = rng.normal(0, 0.01, 300)
    _seed_returns(market, "SPY.US", bench)
    _seed_returns(market, "TWO.US", 2 * bench)
    data = ScreenData(market, ["TWO.US", "SPY.US", "BBB.US"], END)
    beta = data.metric("beta")
    assert beta["SPY.US"] == pytest.approx(1.0)
    assert beta["TWO.US"] == pytest.approx(2.0, rel=0.02)
    assert beta["BBB.US"] == pytest.approx(0.0)
    # another benchmark is one spec field away
    other = ScreenData(market, ["TWO.US"], END, beta_benchmark="TWO.US")
    assert other.metric("beta")["TWO.US"] == pytest.approx(1.0)


def test_no_benchmark_bars_means_no_beta(market):
    assert ScreenData(market, ["AAA.US"], END).metric("beta") == {}


def test_technical_metrics_never_load_bars_into_pandas(market):
    data = ScreenData(market, ["AAA.US", "BBB.US"], END)
    for metric in ("rsi_14", "from_sma_200", "relative_volume", "atr_pct", "beta"):
        data.metric(metric)
    assert "bars" not in data.__dict__ and "adjusted" not in data.__dict__


# ---- SCR-9: the rule's price and dollar volume in the base currency -------------------------


def _fx(lake, rows):
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": b,
                    "quote_currency": q,
                    "observation_date": d,
                    "rate": r,
                    "source": "test",
                }
                for b, q, d, r in rows
            ]
        )
    )


def test_min_price_and_min_adv_compare_in_the_base_currency(market):
    # AAA closes at 20 pence: 0.25 USD at 1.25 dollars a pound
    market.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = 'AAA.US'")
    market.con.execute("UPDATE instruments SET currency = 'USD' WHERE id <> 'AAA.US'")
    _fx(market, [("GBP", "USD", date(2024, 1, 2), 1.25)])
    own = ScreenSpec(sectors=["Tech"], min_price=1.0)
    assert [r.ticker for r in run_screen(market, own, END).rows] == ["AAA.US", "BBB.US"]
    based = own.model_copy(update={"base_currency": "USD"})
    assert [r.ticker for r in run_screen(market, based, END).rows] == ["BBB.US"]
    # 20 pence times 100,000 shares is 25,000 USD a day
    adv = ScreenSpec(sectors=["Tech"], min_adv=30_000, base_currency="USD")
    assert [r.ticker for r in run_screen(market, adv, END).rows] == ["BBB.US"]
    low = ScreenSpec(sectors=["Tech"], min_adv=20_000, base_currency="USD")
    assert [r.ticker for r in run_screen(market, low, END).rows] == ["AAA.US", "BBB.US"]


def test_a_rule_money_filter_without_an_fx_rate_drops_the_name(market):
    market.con.execute("UPDATE instruments SET currency = 'JPY' WHERE id = 'AAA.US'")
    spec = ScreenSpec(sectors=["Tech"], min_price=1.0, base_currency="EUR")
    result = run_screen(market, spec, END)
    assert [r.ticker for r in result.rows] == ["BBB.US"]
    assert result.fx_missing == ["AAA.US"]


# ---- SCR-13: the cache follows the data -----------------------------------------------------


def test_the_data_stamp_moves_when_bars_or_statements_change(market):
    before = data_stamp(market)
    assert data_stamp(market) == before
    seed_path(market, "AAA.US", 10.0, 21.0)
    after_bars = data_stamp(market)
    assert after_bars != before
    market.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "BBB.US",
                    "period_end": date(2024, 9, 30),
                    "frequency": "Q",
                    "filing_date": date(2024, 11, 1),
                    "currency": "USD",
                    "revenue": 5e6,
                    "net_income": 1e5,
                }
            ]
        )
    )
    after_statements = data_stamp(market)
    assert after_statements != after_bars
    # the dividend yield reads the splits
    split = {"ticker": "AAA.US", "date": END, "ratio": 2.0}
    market.upsert_stock_splits(pd.DataFrame([split]))
    assert data_stamp(market) != after_statements


def test_the_cache_misses_when_the_stamp_changes(market):
    cache = ScreenCache(300, 8)
    spec = ScreenSpec(sort_by="price")
    result = run_screen(market, spec, END)
    cache.put(spec, END, result, stamp="a")
    assert cache.get(spec, END, stamp="a") is not None
    assert cache.get(spec, END, stamp="b") is None


# ---- SCR-14: how fresh the data was -----------------------------------------------------------


def test_a_result_states_the_newest_bar_and_statement_it_read(market):
    spec = ScreenSpec(columns=["pe_ratio"])
    result = run_screen(market, spec, END, now=datetime(2025, 1, 2, 12, tzinfo=UTC))
    assert result.last_bar_date == END
    assert result.last_statement_date == date(2024, 9, 30)
    assert result.last_session == END
    assert result.warnings == [] and result.stale == []
    # no fundamental metric: no statement read
    plain = run_screen(market, ScreenSpec(columns=["price"]), END)
    assert plain.last_statement_date is None


def test_bars_older_than_the_last_closed_session_warn(market):
    later = date(2025, 1, 8)
    result = run_screen(
        market, ScreenSpec(columns=["price"]), later, now=datetime(2025, 1, 9, 12, tzinfo=UTC)
    )
    assert result.last_bar_date == END
    assert result.last_session == later and result.stale == ["bars"]
    assert any("2024-12-31" in w and "2025-01-08" in w for w in result.warnings)


@pytest.mark.parametrize("metric", ["factor:ROC20", "setup_nr7"])
def test_a_screen_on_a_factor_alone_still_says_how_old_its_bars_are(market, metric):
    later = date(2025, 1, 8)
    result = run_screen(
        market, ScreenSpec(columns=[metric]), later, now=datetime(2025, 1, 9, 12, tzinfo=UTC)
    )
    assert result.last_bar_date == END and result.stale == ["bars"]


def test_a_screen_on_a_fundamental_factor_states_the_newest_statement(market):
    result = run_screen(market, ScreenSpec(columns=["factor:piotroski_f"]), END)
    assert result.last_statement_date == date(2024, 9, 30)


def test_old_statements_warn(market):
    result = run_screen(
        market,
        ScreenSpec(columns=["pe_ratio"]),
        date(2025, 9, 1),
        now=datetime(2025, 9, 2, tzinfo=UTC),
    )
    assert result.last_statement_date == date(2024, 12, 31)
    assert "statements" in result.stale
    assert any("company figures" in w for w in result.warnings)
    # five months after the period end is still the usual delay
    usual = run_screen(market, ScreenSpec(columns=["pe_ratio"]), date(2025, 6, 2))
    assert not any("company figures" in w for w in usual.warnings)


# ---- SCR-25: why nothing matched ---------------------------------------------------------------


def test_an_empty_screen_says_which_filter_removed_the_most(market):
    spec = ScreenSpec(
        filters=[
            {"metric": "price", "min": 1},
            {"metric": "return_12m", "min": 5},
            {"metric": "pe_ratio", "max": 10},
        ]
    )
    result = run_screen(market, spec, END)
    assert result.matched == 0
    drops = {d.metric: d.removed for d in result.filter_drops}
    assert drops == {"price": 0, "return_12m": 3, "pe_ratio": 3}
    # the most first, ties in filter order
    assert [d.metric for d in result.filter_drops] == ["return_12m", "pe_ratio", "price"]


def test_a_screen_with_matches_still_counts_its_filters(market):
    spec = ScreenSpec(filters=[{"metric": "return_12m", "min": 0.5}])
    result = run_screen(market, spec, END)
    assert [(d.metric, d.removed) for d in result.filter_drops] == [("return_12m", 2)]

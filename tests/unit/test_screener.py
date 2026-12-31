"""The screener (roadmap 20.8): the metric registry, point-in-time metric
values from the lake, filters, sorting, and a rule universe that runs a
screen at each rebalance date."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest
from pydantic import ValidationError

from stonks.screener import ScreenSpec, metric_ids, run_screen
from stonks.screener.data import ScreenData
from stonks.universes import UniverseDefinition, UniverseStore, refresh_universe
from tests.fixtures.screener import END, seed_market


@pytest.fixture
def market(lake):
    return seed_market(lake)


# ---- registry ----------------------------------------------------------------------


def test_metric_registry_names_price_and_fundamental_metrics():
    ids = metric_ids()
    for expected in (
        "price",
        "dollar_volume_20d",
        "return_1m",
        "return_12m",
        "volatility_3m",
        "from_high_52w",
        "market_cap",
        "pe_ratio",
        "pb_ratio",
        "ps_ratio",
        "dividend_yield",
        "net_margin",
        "roe",
        "debt_to_equity",
        "revenue_growth",
    ):
        assert expected in ids
    assert len(ids) == len(set(ids))


def test_spec_rejects_unknown_metrics_and_empty_bounds():
    with pytest.raises(ValidationError, match="unknown metric"):
        ScreenSpec(filters=[{"metric": "nope", "min": 1}])
    with pytest.raises(ValidationError, match="min or max"):
        ScreenSpec(filters=[{"metric": "price"}])
    with pytest.raises(ValidationError, match="min must be"):
        ScreenSpec(filters=[{"metric": "price", "min": 5, "max": 1}])
    with pytest.raises(ValidationError, match="unknown metric"):
        ScreenSpec(sort_by="nope")
    with pytest.raises(ValidationError):
        ScreenSpec(typo=1)


# ---- metric values -------------------------------------------------------------------


def test_price_metrics(market):
    data = ScreenData(market, ["AAA.US", "BBB.US", "CCC.US"], END)
    values = {m: data.metric(m) for m in ("price", "return_12m", "from_high_52w")}
    assert values["price"]["AAA.US"] == pytest.approx(20.0)
    assert values["return_12m"]["AAA.US"] > 0.5
    assert values["return_12m"]["BBB.US"] == pytest.approx(0.0)
    assert values["return_12m"]["CCC.US"] < 0
    assert values["from_high_52w"]["AAA.US"] == pytest.approx(0.0)
    assert values["from_high_52w"]["CCC.US"] < -0.4
    dv = data.metric("dollar_volume_20d")
    assert dv["BBB.US"] == pytest.approx(50.0 * 100_000)
    assert data.metric("volatility_3m")["BBB.US"] == pytest.approx(0.0)


def test_fundamentals_are_point_in_time(market):
    data = ScreenData(market, ["AAA.US", "BBB.US", "CCC.US"], END)
    # TTM net income is three 1M quarters and one 0.5M quarter: the 9e9
    # quarter was filed in 2025, after the screen date (P12)
    assert data.metric("pe_ratio")["AAA.US"] == pytest.approx(2e8 / 3.5e6)
    assert data.metric("pb_ratio")["AAA.US"] == pytest.approx(10.0)
    assert data.metric("ps_ratio")["AAA.US"] == pytest.approx(2e8 / 3.8e7)
    assert data.metric("net_margin")["AAA.US"] == pytest.approx(3.5e6 / 3.8e7)
    assert data.metric("roe")["AAA.US"] == pytest.approx(3.5e6 / 2e7)
    assert data.metric("debt_to_equity")["AAA.US"] == pytest.approx(0.5)
    assert data.metric("revenue_growth")["AAA.US"] == pytest.approx(3.8e7 / 3.2e7 - 1)
    assert data.metric("dividend_yield")["BBB.US"] == pytest.approx(2.0 / 50.0)
    # a loss has no P/E, and a name with no statements has no value at all
    assert "CCC.US" not in data.metric("pe_ratio")
    assert "BBB.US" not in data.metric("net_margin")
    later = ScreenData(market, ["AAA.US"], date(2025, 3, 1))
    assert later.metric("roe")["AAA.US"] > 100


def test_market_cap_falls_back_to_price_times_shares(market):
    market.con.execute("DELETE FROM market_cap_history")
    data = ScreenData(market, ["AAA.US"], END)
    assert data.metric("market_cap")["AAA.US"] == pytest.approx(20.0 * 1e6)


def test_a_dead_ticker_has_no_price(market):
    data = ScreenData(market, ["AAA.US"], date(2025, 6, 1))
    assert data.metric("price") == {}


# ---- screens ---------------------------------------------------------------------------


def test_base_filters_come_from_the_universe_rule(market):
    result = run_screen(market, ScreenSpec(sectors=["Tech"]), END)
    assert [r.ticker for r in result.rows] == ["AAA.US", "BBB.US"]
    assert result.candidates == 2
    assert result.rows[0].name == "Aaa Inc"


def test_rows_carry_the_instrument_currency(market):
    market.con.execute("UPDATE instruments SET currency = 'EUR' WHERE id = 'AAA.US'")
    rows = run_screen(market, ScreenSpec(sectors=["Tech"]), END).rows
    assert rows[0].currency == "EUR"
    assert rows[1].currency is None


def test_filters_sort_and_limit(market):
    spec = ScreenSpec(filters=[{"metric": "return_12m", "min": 0.5}])
    assert [r.ticker for r in run_screen(market, spec, END).rows] == ["AAA.US"]
    spec = ScreenSpec(sort_by="price", descending=True, limit=2)
    result = run_screen(market, spec, END)
    assert [r.ticker for r in result.rows] == ["BBB.US", "AAA.US"]
    assert result.matched == 3 and result.truncated
    assert set(result.rows[0].values) == {"price"}
    spec = ScreenSpec(sort_by="price", descending=False, columns=["return_1m"])
    rows = run_screen(market, spec, END).rows
    assert [r.ticker for r in rows] == ["CCC.US", "AAA.US", "BBB.US"]
    assert set(rows[0].values) == {"price", "return_1m"}


def test_a_missing_value_fails_its_filter_and_sorts_last(market):
    spec = ScreenSpec(filters=[{"metric": "pe_ratio", "max": 100}])
    assert [r.ticker for r in run_screen(market, spec, END).rows] == ["AAA.US"]
    spec = ScreenSpec(sort_by="pe_ratio")
    rows = run_screen(market, spec, END).rows
    assert rows[0].ticker == "AAA.US"
    assert rows[1].values["pe_ratio"] is None


def test_universe_id_narrows_the_candidates(market):
    UniverseStore(market).save(
        UniverseDefinition(id="two", kind="list", spec={"tickers": ["BBB.US", "CCC.US"]})
    )
    refresh_universe(market, "two", as_of=END)
    result = run_screen(market, ScreenSpec(universe_id="two", sectors=["Tech"]), END)
    assert [r.ticker for r in result.rows] == ["BBB.US"]
    with pytest.raises(KeyError):
        run_screen(market, ScreenSpec(universe_id="ghost"), END)


def test_rule_universe_runs_the_screen_at_each_rebalance(market):
    UniverseStore(market).save(
        UniverseDefinition(
            id="rising",
            kind="rule",
            spec={
                "start": "2024-06-03",
                "end": "2024-12-31",
                "rebalance": "monthly",
                "filters": [{"metric": "return_3m", "min": 0.01}],
            },
        )
    )
    refresh_universe(market, "rising", as_of=END)
    tickers = set(market.get_universe_membership("rising")["ticker"])
    assert tickers == {"AAA.US"}


def test_rule_universe_top_n(market):
    UniverseStore(market).save(
        UniverseDefinition(
            id="top1",
            kind="rule",
            spec={"start": "2024-12-02", "sort_by": "price", "limit": 1},
        )
    )
    refresh_universe(market, "top1", as_of=END)
    assert set(market.get_universe_membership("top1")["ticker"]) == {"BBB.US"}


def test_rule_universe_on_a_missing_universe_is_a_value_error(market):
    UniverseStore(market).save(
        UniverseDefinition(
            id="orphan", kind="rule", spec={"start": "2024-12-02", "universe_id": "ghost"}
        )
    )
    with pytest.raises(ValueError, match="ghost"):
        refresh_universe(market, "orphan", as_of=END)


def test_annual_statements_when_quarters_are_missing(market):
    market.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "BBB.US",
                    "period_end": date(2022, 12, 31),
                    "frequency": "A",
                    "filing_date": date(2023, 3, 1),
                    "currency": "USD",
                    "revenue": 1e8,
                    "net_income": 1e7,
                },
                {
                    "ticker": "BBB.US",
                    "period_end": date(2023, 12, 31),
                    "frequency": "A",
                    "filing_date": None,
                    "currency": "USD",
                    "revenue": 1.2e8,
                    "net_income": 1.2e7,
                },
            ]
        )
    )
    data = ScreenData(market, ["BBB.US"], END)
    assert data.metric("net_margin")["BBB.US"] == pytest.approx(0.1)
    assert data.metric("revenue_growth")["BBB.US"] == pytest.approx(0.2)


def test_no_candidates_reads_nothing(market):
    data = ScreenData(market, [], END)
    for metric in metric_ids():
        assert data.metric(metric) == {}


# ---- review 2026-09-27: statements read the version known on the date (P12) -----------


def _income(ticker: str, net_income: float, filed: date | None) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "ticker": ticker,
                "period_end": date(2023, 12, 31),
                "frequency": "A",
                "filing_date": filed,
                "currency": "USD",
                "revenue": 1e8,
                "net_income": net_income,
            }
        ]
    )


def test_a_restatement_seen_later_does_not_leak_backward(market):
    market.upsert_income_statement(_income("BBB.US", 1e7, date(2024, 3, 1)))
    market.upsert_income_statement(_income("BBB.US", -5e7, date(2024, 3, 1)))
    data = ScreenData(market, ["BBB.US"], END)
    assert data.metric("net_margin")["BBB.US"] == pytest.approx(0.1)


def test_a_statement_is_usable_the_day_after_its_filing(market):
    market.upsert_income_statement(_income("BBB.US", 1e7, date(2024, 3, 1)))
    assert "BBB.US" not in ScreenData(market, ["BBB.US"], date(2024, 3, 1)).metric("net_margin")
    assert "BBB.US" in ScreenData(market, ["BBB.US"], date(2024, 3, 2)).metric("net_margin")


def test_a_missing_filing_date_uses_the_lakes_lag(market):
    market.upsert_income_statement(_income("BBB.US", 1e7, None))
    # 60 days after the period end: the lake's 90-day stand-in says not yet
    assert "BBB.US" not in ScreenData(market, ["BBB.US"], date(2024, 2, 29)).metric("net_margin")


# ---- base currency (REQ-UNIV-SCR-9, Owner UNIV3) -------------------------------------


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


def test_money_metrics_compare_in_one_base_currency(market):
    # AAA trades in pence: 20 GBX is 0.20 GBP, 0.25 USD at 1.25
    market.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = 'AAA.US'")
    market.con.execute("UPDATE instruments SET currency = 'USD' WHERE id <> 'AAA.US'")
    _fx(market, [("GBP", "USD", date(2024, 1, 2), 1.25)])
    spec = ScreenSpec(sectors=["Tech"], sort_by="price", descending=False, base_currency="USD")
    result = run_screen(market, spec, END)
    assert result.base_currency == "USD"
    assert [r.ticker for r in result.rows] == ["AAA.US", "BBB.US"]
    assert result.rows[0].values["price"] == pytest.approx(20.0 / 100 * 1.25)
    assert result.rows[1].values["price"] == pytest.approx(50.0)
    cheap = ScreenSpec(filters=[{"metric": "price", "max": 1.0}], base_currency="USD")
    assert [r.ticker for r in run_screen(market, cheap, END).rows] == ["AAA.US"]


def test_a_missing_fx_rate_drops_the_value_and_names_the_ticker(market):
    market.con.execute("UPDATE instruments SET currency = 'JPY' WHERE id = 'AAA.US'")
    spec = ScreenSpec(sectors=["Tech"], columns=["price"], base_currency="EUR")
    result = run_screen(market, spec, END)
    # BBB stores no currency, so it counts as already in the base
    assert result.fx_missing == ["AAA.US"]
    assert [r.values["price"] for r in result.rows] == [None, pytest.approx(50.0)]


def test_percent_metrics_are_never_converted(market):
    market.con.execute("UPDATE instruments SET currency = 'GBX'")
    plain = run_screen(market, ScreenSpec(columns=["return_12m"]), END).rows
    based = run_screen(market, ScreenSpec(columns=["return_12m"], base_currency="EUR"), END).rows
    assert [r.values for r in plain] == [r.values for r in based]


def test_base_currency_must_be_an_iso_code():
    with pytest.raises(ValidationError):
        ScreenSpec(base_currency="usd")


# ---- valuation ratios in one currency (platform review item 14, P12) ------------------


def _reported_in(lake, currency: str, *tables: str) -> None:
    for table in tables:
        for name in (table, f"{table}_versions"):
            lake.con.execute(f"UPDATE {name} SET currency = ? WHERE ticker = 'AAA.US'", [currency])


def test_valuation_ratios_convert_the_statements_to_the_quote_currency(market):
    # AAA quotes in pence and files in dollars: 2e8 GBX is 2e6 GBP, 2.5e6 USD
    market.con.execute("UPDATE instruments SET currency = 'GBX' WHERE id = 'AAA.US'")
    _fx(market, [("GBP", "USD", date(2024, 1, 2), 1.25)])
    data = ScreenData(market, ["AAA.US"], END)
    assert data.metric("pe_ratio")["AAA.US"] == pytest.approx(2.5e6 / 3.5e6)
    assert data.metric("pb_ratio")["AAA.US"] == pytest.approx(2.5e6 / 2e7)
    assert data.metric("ps_ratio")["AAA.US"] == pytest.approx(2.5e6 / 3.8e7)


def test_valuation_ratios_of_a_receipt_on_foreign_statements(market):
    # quoted in USD, files in TWD at 32 TWD to the dollar
    market.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'AAA.US'")
    _reported_in(market, "TWD", "income_statement", "balance_sheet")
    _fx(market, [("USD", "TWD", date(2024, 1, 2), 32.0)])
    data = ScreenData(market, ["AAA.US"], END)
    assert data.metric("pe_ratio")["AAA.US"] == pytest.approx(2e8 / (3.5e6 / 32))
    assert data.metric("pb_ratio")["AAA.US"] == pytest.approx(2e8 / (2e7 / 32))


def test_valuation_ratios_need_a_rate_known_on_the_date(market):
    market.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'AAA.US'")
    _reported_in(market, "TWD", "income_statement")
    # the only rate is from after the screen date: never used (P12), never guessed
    _fx(market, [("USD", "TWD", date(2025, 1, 2), 32.0)])
    data = ScreenData(market, ["AAA.US"], END)
    assert "AAA.US" not in data.metric("pe_ratio")
    assert "AAA.US" in data.fx_missing


def test_valuation_ratios_in_one_currency_need_no_rate(market):
    market.con.execute("UPDATE instruments SET currency = 'USD' WHERE id = 'AAA.US'")
    data = ScreenData(market, ["AAA.US"], END)
    assert data.metric("pe_ratio")["AAA.US"] == pytest.approx(2e8 / 3.5e6)
    assert data.fx_missing == set()


# ---- the SEC's figures as filed (REQ-LEAD-HIST-12) -------------------------------------


def _filed_fact(lake, ticker, item, concept, value, *, filed=date(2024, 2, 20), start=None):
    n = lake.con.execute("SELECT count(*) FROM filed_fact_versions").fetchone()[0]
    lake.con.execute(
        "INSERT INTO filed_fact_versions (ticker, issuer_cik, line_item, concept, unit,"
        " period_start, period_end, form, accession_number, filing_date, known_at,"
        " known_at_basis, value, source, natural_key)"
        " VALUES (?, '1', ?, ?, 'USD', ?, DATE '2023-12-30', '10-K', ?, ?,"
        " CAST(? AS DATE) + INTERVAL 1 DAY, 'filing_date', ?, 'edgar', ?)",
        [ticker, item, concept, start, f"a{n}", filed, filed, value, f"n{n}"],
    )


def test_a_screen_reads_the_figure_as_filed_before_the_vendors(market):
    market.upsert_income_statement(_income("BBB.US", 1e7, date(2024, 2, 20)))
    year = date(2023, 1, 1)
    _filed_fact(market, "BBB.US", "net_income", "us-gaap:NetIncomeLoss", 2e7, start=year)
    _filed_fact(
        market,
        "BBB.US",
        "net_income",
        "us-gaap:NetIncomeLoss",
        -1e7,
        start=year,
        filed=date(2025, 2, 20),  # a correction after the screen date
    )
    # the filed profit over the vendor's revenue, in the one period they share
    assert ScreenData(market, ["BBB.US"], END).metric("net_margin")["BBB.US"] == pytest.approx(0.2)
    # and, like the vendor's, from the day after its filing
    assert "BBB.US" not in ScreenData(market, ["BBB.US"], date(2024, 2, 20)).metric("net_margin")


def test_a_name_only_the_sec_has_gets_its_values(market):
    year = date(2023, 1, 1)
    _filed_fact(market, "BBB.US", "net_income", "us-gaap:NetIncomeLoss", 2e7, start=year)
    _filed_fact(market, "BBB.US", "revenue", "us-gaap:Revenues", 1e8, start=year)
    equity = "us-gaap:StockholdersEquity"
    _filed_fact(market, "BBB.US", "total_stockholder_equity", equity, 5e7)
    _filed_fact(market, "BBB.US", "long_term_debt", "us-gaap:LongTermDebtNoncurrent", 1e7)
    data = ScreenData(market, ["BBB.US"], END)
    assert data.metric("net_margin")["BBB.US"] == pytest.approx(0.2)
    assert data.metric("roe")["BBB.US"] == pytest.approx(0.4)
    # its short term debt is not in the SEC data, so the ratio is not guessed
    assert "BBB.US" not in data.metric("debt_to_equity")


def _dividend(ticker: str, ex: date, amount: float) -> dict:
    return {
        "ticker": ticker,
        "ex_date": ex,
        "amount": amount,
        "currency": "USD",
        "pay_date": None,
        "record_date": None,
        "declaration_date": None,
    }


def test_the_dividend_yield_counts_each_payment_in_the_shares_of_the_price(market):
    """REQ-UNIV-SCR-5: a payment is stored per share of its ex-date. After a
    10:1 split a payment before it counts a tenth, one after it counts whole.
    A split after the date is not known yet (P12)."""
    split = END - timedelta(days=60)
    market.upsert_dividends(
        pd.DataFrame(
            [
                _dividend("CCC.US", split - timedelta(days=30), 5.0),
                _dividend("CCC.US", split + timedelta(days=30), 0.5),
            ]
        )
    )
    market.upsert_stock_splits(
        pd.DataFrame(
            [
                {"ticker": "CCC.US", "date": split, "ratio": 10.0},
                {"ticker": "CCC.US", "date": END + timedelta(days=1), "ratio": 4.0},
            ]
        )
    )
    data = ScreenData(market, ["BBB.US", "CCC.US"], END)
    assert data.dividends_ttm["CCC.US"] == pytest.approx(0.5 + 0.5)
    assert data.dividends_ttm["BBB.US"] == pytest.approx(2.0)
    before = ScreenData(market, ["CCC.US"], split - timedelta(days=1))
    assert before.dividends_ttm["CCC.US"] == pytest.approx(5.0)


def test_a_split_newer_than_the_last_price_waits_for_a_price_in_the_new_shares(market):
    """The price is still per old share, so the payments stay per old share."""
    day = END + timedelta(days=3)
    market.upsert_stock_splits(pd.DataFrame([{"ticker": "BBB.US", "date": day, "ratio": 10.0}]))
    data = ScreenData(market, ["BBB.US"], day)
    assert data.metric("dividend_yield")["BBB.US"] == pytest.approx(2.0 / 50.0)

"""A backtest keeps its money in one currency, in its major unit
(REQ-LAB-DATA-15)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.app.lab_outcome import price_currency
from stonks.backtest.benchmark import benchmark_curve
from stonks.backtest.costs import AssetClassCosts, CostModelSettings, CurrencyConversionCosts
from stonks.backtest.costs_paid import CostRules, costs_paid
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.interval import Interval
from stonks.core.types import Order, Portfolio
from stonks.fx.account import AccountMoney, account_currency, load_account_money, rate_gaps
from stonks.lab.backtesting import trade_bars
from stonks.lab.dataset import LabDataset
from stonks.lab.preflight import run_preflight

START, END = date(2024, 1, 2), date(2024, 1, 31)
DAYS = pd.bdate_range(START, END)


def _bars(lake, ticker, closes, opens=None):
    closes = np.broadcast_to(np.asarray(closes, dtype=float), len(DAYS))
    opens = closes if opens is None else np.broadcast_to(np.asarray(opens, float), len(DAYS))
    lake.upsert_bars(
        pd.DataFrame(
            {
                "ticker": ticker,
                "timestamp": DAYS,
                "open": opens,
                "high": np.maximum(opens, closes),
                "low": np.minimum(opens, closes),
                "close": closes,
                "adj_close": closes,
                "volume": 1_000_000,
            }
        ),
        Interval.DAY_1,
    )


def _instrument(lake, ticker, currency):
    lake.con.execute(
        "INSERT INTO instruments (id, asset_class, currency) VALUES (?, 'equity', ?)",
        [ticker, currency],
    )


def _rates(lake, by_day, base="EUR", quote="USD"):
    for day, rate in by_day.items():
        lake.con.execute(
            "INSERT INTO fx_rates (base_currency, quote_currency, observation_date, rate, source)"
            " VALUES (?, ?, ?, ?, 'test')",
            [base, quote, day, rate],
        )


def _daily(rate, first=date(2023, 12, 29)):
    return {d.date(): rate for d in pd.bdate_range(first, END)}


class Scripted:
    """Places the orders written for a bar, by its number."""

    id = "scripted"
    applicable_asset_classes = ("equity",)

    def __init__(self, orders):
        self._orders, self._n = orders, 0
        self.seen = []

    def estimate_return(self, ticker, as_of, lake):
        return 1.0

    def decide(self, my_picks, portfolio, prices, as_of):
        self.seen.append((dict(prices), dict(portfolio.entries or {}), portfolio.price_units))
        found = self._orders.get(self._n, [])
        self._n += 1
        return [
            Order(f"{self._n}:{t}:{side}", t, side, qty, strategy_id=self.id, **kw)
            for t, side, qty, kw in found
        ]


def _run(lake, universe, orders, *, cash=10_000.0, costs=None, currency=None, **config):
    strategy = Scripted(orders)
    broker = SimulatedBroker(
        Portfolio(cash=cash, positions={}), cost_model=costs.build() if costs else None
    )
    bt = Backtester(
        [strategy],
        broker,
        lake,
        BacktestConfig(
            start=START, end=END, universe=universe, account_currency=currency, **config
        ),
    )
    return bt.run(), broker, strategy, bt


# ---- pence and pounds --------------------------------------------------------------


@pytest.fixture
def london(lake):
    _bars(lake, "L.LSE", 250.0)  # 2.50 pounds
    _instrument(lake, "L.LSE", "GBX")
    return lake


def test_ten_thousand_means_ten_thousand_pounds(london):
    """Fault 7: 10,000 bought 40 shares of 2.50 pounds, 100 pounds in all."""
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    broker = SimulatedBroker(Portfolio(cash=10_000.0, positions={}))
    config = BacktestConfig(start=START, end=END, universe=["L.LSE"])
    report = Backtester([BuyAndHold({"ticker": "L.LSE"})], broker, london, config).run()
    (fill,) = broker.fills
    assert (fill.quantity, fill.price) == (pytest.approx(4_000.0), pytest.approx(2.5))
    assert report.currency == "GBP"
    assert report.converted_from == ()
    assert report.equity_curve[-1] == pytest.approx(10_000.0)


def test_the_least_fee_of_a_london_order_is_a_pound_not_a_penny(london):
    costs = CostModelSettings(default=AssetClassCosts(fee_bps=0.5, fee_min=1.0))
    _, broker, _, _ = _run(london, ["L.LSE"], {0: [("L.LSE", "buy", 400, {})]}, costs=costs)
    (fill,) = broker.fills
    assert fill.fee == pytest.approx(1.0)  # 1,000 pounds of shares


def test_a_dividend_in_pence_pays_pounds(london):
    london.con.execute(
        "INSERT INTO dividends (ticker, ex_date, amount) VALUES ('L.LSE', '2024-01-10', 10.0)"
    )
    report, broker, _, _ = _run(london, ["L.LSE"], {0: [("L.LSE", "buy", 100, {})]})
    (paid,) = report.corporate_actions
    assert paid.cash_delta == pytest.approx(10.0)  # 100 shares at 10 pence


def test_a_strategy_is_told_the_unit_of_the_bars(london):
    _, _, strategy, _ = _run(london, ["L.LSE"], {0: [("L.LSE", "buy", 100, {})]})
    prices, entries, units = strategy.seen[-1]
    assert prices["L.LSE"] == pytest.approx(2.5)
    assert units["L.LSE"] == pytest.approx(0.01)
    assert entries["L.LSE"].price == pytest.approx(2.5)
    assert entries["L.LSE"].price / entries["L.LSE"].unit == pytest.approx(250.0)


# ---- one account currency ----------------------------------------------------------


@pytest.fixture
def mixed(lake):
    _bars(lake, "A.US", 100.0)
    _bars(lake, "B.PA", 50.0)
    _instrument(lake, "A.US", "USD")
    _instrument(lake, "B.PA", "EUR")
    return lake


def test_shares_of_two_currencies_share_one_book(mixed):
    _rates(mixed, _daily(1.25))
    orders = {0: [("A.US", "buy", 10, {}), ("B.PA", "buy", 10, {})]}
    report, broker, _, _ = _run(mixed, ["A.US", "B.PA"], orders, currency="EUR")
    prices = {f.ticker: f.price for f in broker.fills}
    assert prices == {"A.US": pytest.approx(80.0), "B.PA": pytest.approx(50.0)}
    assert broker.fetch_portfolio().cash == pytest.approx(10_000 - 800 - 500)
    assert (report.currency, report.converted_from) == ("EUR", ("USD",))
    assert report.equity_curve[-1] == pytest.approx(10_000.0)


def test_a_holding_follows_its_currency_even_with_a_flat_price(mixed):
    rates = _daily(1.25)
    rates[END] = 1.0  # the dollar gains 25% on the last day
    _rates(mixed, rates)
    report, *_ = _run(mixed, ["A.US", "B.PA"], {0: [("A.US", "buy", 10, {})]}, currency="EUR")
    assert report.equity_curve[-2] == pytest.approx(10_000.0)
    assert report.equity_curve[-1] == pytest.approx(10_200.0)


def test_a_fill_at_the_open_never_uses_that_days_rate(mixed):
    """A stored rate is its day's close (P12)."""
    rates = _daily(1.25)
    rates[DAYS[1].date()] = 2.0
    _rates(mixed, rates)
    _, broker, _, _ = _run(mixed, ["A.US"], {0: [("A.US", "buy", 10, {})]}, currency="EUR")
    assert broker.fills[0].price == pytest.approx(80.0)


def test_a_currency_move_never_changes_what_a_position_cost(mixed):
    rates = _daily(1.25)
    rates[END] = 1.0
    _rates(mixed, rates)
    _, _, strategy, _ = _run(mixed, ["A.US"], {0: [("A.US", "buy", 10, {})]}, currency="EUR")
    prices, entries, _ = strategy.seen[-1]
    assert prices["A.US"] == pytest.approx(100.0)
    assert entries["A.US"].price == pytest.approx(prices["A.US"])  # no gain, no loss


def test_a_limit_stays_where_the_market_sees_it(mixed):
    """A limit at 80 euros is 100 dollars. The dollar falls overnight: the
    order still waits at 100 dollars."""
    from stonks.backtest.fills import ExecutionSettings

    _bars(mixed, "A.US", 100.0, opens=100.0)
    rates = _daily(1.25)
    rates[DAYS[1].date()] = 1.6
    _rates(mixed, rates)
    strategy = Scripted({0: [("A.US", "buy", 10, {"order_type": "limit", "limit_price": 80.0})]})
    broker = SimulatedBroker.from_execution(
        Portfolio(cash=10_000.0, positions={}), ExecutionSettings(model="bar")
    )
    config = BacktestConfig(start=START, end=END, universe=["A.US"], account_currency="EUR")
    Backtester([strategy], broker, mixed, config).run()
    (fill,) = broker.fills
    assert fill.price == pytest.approx(80.0)


def test_nothing_is_bought_without_a_rate(mixed):
    _rates(mixed, {date(2024, 1, 17): 1.25, date(2024, 1, 18): 1.25})
    buy = [("A.US", "buy", 1, {})]
    orders = dict.fromkeys(range(len(DAYS)), buy)
    _, broker, _, _ = _run(mixed, ["A.US"], orders, currency="EUR")
    decided = {f.filled_at.date() for f in broker.fills}
    # from the first rate until it is more than one trading day old
    assert decided == {date(2024, 1, 18), date(2024, 1, 19), date(2024, 1, 22)}


def test_pipeline_and_strategy_routes_agree(mixed):
    _rates(mixed, _daily(1.25))

    class Hold(Scripted):
        def decide(self, my_picks, portfolio, prices, as_of):
            if portfolio.positions:
                return []
            weight = portfolio.cash / len(my_picks)
            return [
                Order(f"{as_of}:{t}", t, "buy", weight / prices[t], strategy_id=self.id)
                for _, t in my_picks
            ]

    def run(construction):
        broker = SimulatedBroker(Portfolio(cash=10_000.0, positions={}))
        config = BacktestConfig(
            start=START,
            end=END,
            universe=["A.US", "B.PA"],
            account_currency="EUR",
            construction=construction,
        )
        Backtester([Hold({})], broker, mixed, config).run()
        return dict(broker.fetch_portfolio().positions)

    alone, pipeline = run(None), run("equal_weight_top_n")
    assert alone["A.US"] * 80 == pytest.approx(alone["B.PA"] * 50)
    assert pipeline["A.US"] * 80 == pytest.approx(pipeline["B.PA"] * 50, rel=1e-6)


def test_one_currency_reads_no_rate_and_costs_nothing_to_convert(mixed):
    costs = CostModelSettings(conversion=CurrencyConversionCosts(commission_min=5.0))
    report, broker, _, bt = _run(mixed, ["A.US"], {0: [("A.US", "buy", 10, {})]}, costs=costs)
    assert not bt.money.converts and report.currency == "USD"
    assert broker.fills[0].fee == 0.0


# ---- conversion costs --------------------------------------------------------------


def test_a_foreign_share_pays_for_the_conversion_each_way(mixed):
    _rates(mixed, _daily(1.25))
    costs = CostModelSettings(
        default=AssetClassCosts(fee_min=1.0),
        conversion=CurrencyConversionCosts(commission_bps=0.2, commission_min=2.0, spread_bps=10),
    )
    orders = {0: [("A.US", "buy", 10, {}), ("B.PA", "buy", 10, {})], 2: [("A.US", "sell", 10, {})]}
    report, broker, _, _ = _run(mixed, ["A.US", "B.PA"], orders, costs=costs, currency="EUR")
    buy, home, sell = broker.fills
    # a least fee of 1 dollar is 0.80 euro, the conversion is 2 + 0.1% of 800
    assert buy.fee == pytest.approx(0.8 + 2.8) == sell.fee
    assert home.fee == pytest.approx(1.0)
    paid = costs_paid(broker, CostRules("custom", costs), start=10_000.0)
    assert paid.conversion == pytest.approx(5.6)
    assert paid.fees == pytest.approx(2.6)
    assert paid.total == pytest.approx(8.2)


def test_the_conversion_cost_scales_with_the_cost_stress():
    typical = CostModelSettings.realistic()
    assert typical.conversion.cost(10_000.0) == pytest.approx(3.0)
    assert typical.conversion.cost(50.0) == pytest.approx(0.505)  # at most 1% as commission
    assert typical.scaled(2.0).conversion.cost(10_000.0) == pytest.approx(6.0)
    assert typical.scaled(0.0).conversion.cost(10_000.0) == 0.0


# ---- the helper, benchmark and marks -----------------------------------------------


def test_the_account_currency_is_asked_for_or_the_most_common():
    basket = {"A": "USD", "B": "USD", "C": "GBP"}
    assert account_currency(basket) == "USD"
    assert account_currency({"A": "USD", "C": "GBP"}) == "GBP"  # a tie: by name
    assert account_currency(basket, "gbx") == "GBP"
    assert account_currency({}) is None


def test_a_weekly_bar_closes_at_its_last_days_rate(mixed):
    _rates(mixed, {date(2024, 1, 5): 1.0, date(2024, 1, 7): 2.0, date(2024, 1, 8): 4.0})
    weekly = load_account_money(mixed, ["A.US"], currency="EUR", interval=Interval.WEEK_1)
    fx = weekly.at_close(date(2024, 1, 1))
    assert fx is not None and fx.rate("A.US") == pytest.approx(0.5)
    hourly = load_account_money(mixed, ["A.US"], currency="EUR", interval=Interval.HOUR_1)
    fx = hourly.at_close(pd.Timestamp("2024-01-08 15:00").to_pydatetime())
    assert fx is not None and fx.rate("A.US") == pytest.approx(0.5)


def test_an_unknown_currency_is_not_named(mixed):
    assert load_account_money(mixed, ["A.US", "NEW.US"]).label is None
    assert load_account_money(mixed, ["A.US", "NEW.US"]).currency == "USD"
    assert load_account_money(mixed, ["A.US", "NEW.US"], currency="USD").label == "USD"
    assert AccountMoney().label is None


def test_the_benchmark_is_held_in_the_books_currency(mixed):
    rates = _daily(1.25)
    rates[END] = 1.0
    _rates(mixed, rates)
    days = [d.date() for d in DAYS]
    own = benchmark_curve(mixed, "A.US", days)
    held = benchmark_curve(mixed, "A.US", days, currency="EUR")
    assert own is not None and own.values[-1] == pytest.approx(1.0)
    assert held is not None and held.values[-1] == pytest.approx(1.25)


def test_a_benchmark_with_no_rate_is_left_out(mixed):
    days = [d.date() for d in DAYS]
    assert benchmark_curve(mixed, "A.US", days, currency="EUR") is None
    ew = benchmark_curve(mixed, "EW", days, universe=["A.US", "B.PA"], currency="EUR")
    assert ew is not None and ew.members == ("B.PA",)


def test_open_lots_are_marked_in_the_money_the_fills_are_in(mixed):
    _rates(mixed, _daily(1.25))
    money = load_account_money(mixed, ["A.US", "B.PA"], currency="EUR")
    config = BacktestConfig(start=START, end=END, universe=["A.US", "B.PA"])
    bars = trade_bars(mixed, config, ["A.US", "B.PA"], money)
    assert bars is not None
    assert set(bars.groupby("ticker")["close"].first().round(6).to_dict().items()) == {
        ("A.US", 80.0),
        ("B.PA", 50.0),
    }


# ---- the checks before a run -------------------------------------------------------


def test_the_gaps_name_the_pair(mixed):
    money = load_account_money(mixed, ["A.US"], currency="EUR")
    assert "USD to EUR" in rate_gaps(money, START, END)["USD"]
    _rates(mixed, _daily(1.25))
    money = load_account_money(mixed, ["A.US"], currency="EUR")
    assert rate_gaps(money, START, END) == {}


def test_the_preflight_refuses_a_mix_without_rates_and_runs_it_with(mixed):
    def codes():
        ds = LabDataset(
            lake=mixed,
            universe=["A.US", "B.PA"],
            start=START,
            end=END,
            benchmark="none",
            account_currency="EUR",
        )
        return {i.code: i for i in run_preflight(ds).issues}

    issue = codes()["missing_fx_rates"]
    assert issue.severity == "error"
    assert "stonks ingest fx --pairs USDEUR" in issue.message and ";" not in issue.message
    _rates(mixed, _daily(1.25))
    assert "missing_fx_rates" not in codes()


def test_an_options_result_still_names_the_lakes_unit(london):
    assert price_currency(london, ["L.LSE"]) == "GBX"


def test_the_preflight_warns_when_the_benchmark_cannot_be_converted(mixed):
    dataset = LabDataset(
        lake=mixed,
        universe=["B.PA"],
        start=START,
        end=END,
        benchmark="A.US",
    )
    (issue,) = [i for i in run_preflight(dataset).issues if i.code == "benchmark_no_fx_rates"]
    assert issue.severity == "warning"
    assert "USD" in issue.message and "EUR" in issue.message


# ---- the record of a run -----------------------------------------------------------


def _dataset(lake, universe, currency=None):
    return LabDataset(
        lake=lake,
        universe=universe,
        start=START,
        end=END,
        benchmark="none",
        account_currency=currency,
    )


def test_a_rerun_keeps_the_currency_that_was_asked_for(mixed):
    from stonks.lab.manifest import build_manifest

    asked = build_manifest(None, _dataset(mixed, ["A.US"], "EUR"), {})
    assert asked["backtest"]["account_currency"] == "EUR"
    assert "account_currency" not in build_manifest(None, _dataset(mixed, ["A.US"]), {})["backtest"]


def test_a_changed_rate_changes_the_data_of_a_run_that_converts_only(mixed):
    from stonks.lab.manifest import data_fingerprint

    def prints():
        return (
            data_fingerprint(_dataset(mixed, ["A.US"], "EUR"))["hash"],
            data_fingerprint(_dataset(mixed, ["A.US"]))["hash"],
        )

    _rates(mixed, _daily(1.25))
    before = prints()
    mixed.con.execute("UPDATE fx_rates SET rate = 1.5 WHERE observation_date = '2024-01-10'")
    after = prints()
    assert before[0] != after[0]
    assert before[1] == after[1]


def test_a_backtest_without_rates_is_refused_before_a_job_starts(mixed):
    from stonks.app.errors import ValidationError
    from stonks.app.lab import BacktestRequest, refuse_missing_rates

    def request(currency=None):
        return BacktestRequest(
            strategy={"class_path": "stonks.strategies.examples.buy_and_hold:BuyAndHold"},
            universe=["A.US", "B.PA"],
            start=START,
            end=END,
            account_currency=currency,
        )

    names = ["A.US", "B.PA"]
    with pytest.raises(ValidationError, match="USD to EUR"):
        refuse_missing_rates(names, request(), mixed, Interval.DAY_1)
    _rates(mixed, _daily(1.25))
    refuse_missing_rates(names, request(), mixed, Interval.DAY_1)
    refuse_missing_rates(names, request("USD"), mixed, Interval.DAY_1)

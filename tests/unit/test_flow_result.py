"""The honest summary of a rule strategy's result (REQ-FLOW-HONEST-5, -10,
-11, -12, REQ-FLOW-TEST-8, -9)."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from stonks.app.fair_tests import Flow, TestCheck
from stonks.app.flow_result import (
    _NEXT,
    _VERDICTS,
    MAX_TRADES,
    Holding,
    flow_result,
    unjudged_benchmark,
)
from stonks.app.lab_views import BenchmarkStatsView
from stonks.backtest.benchmark import BenchmarkCurve
from stonks.backtest.report import BacktestReport, compute_report
from stonks.backtest.trades import RoundTrip, TradeStats
from stonks.stats.sharpe import expected_max_sharpe
from stonks.strategies.rules import TEMPLATES
from stonks.strategies.rules.meaning import RuleInside
from stonks.strategies.rules.tunable import tunable_numbers

SPEC = TEMPLATES["sma_trend_following"].spec
START = date(2019, 1, 1)


def _days(years: float) -> list[date]:
    out, day = [], START
    while len(out) < round(252 * years) + 1:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def _curve(days: list[date], yearly_sharpe: float, vol: float = 0.01) -> list[float]:
    """A curve whose Sharpe is exactly ``yearly_sharpe``."""
    noise = np.random.default_rng(7).normal(size=len(days) - 1)
    noise = (noise - noise.mean()) / noise.std(ddof=1)
    returns = vol * (noise + yearly_sharpe / np.sqrt(252))
    return [100.0, *(100.0 * np.cumprod(1 + returns))]


def _report(years=5.0, sharpe=1.0, n_trades=64, n_open=1, trades=()) -> BacktestReport:
    days = _days(years)
    report = compute_report("rule_strategy", days, _curve(days, sharpe))
    return replace(
        report,
        trade_stats=TradeStats(n_trades=n_trades, n_open=n_open, win_rate=0.6),
        trades=tuple(trades),
    )


def _held(report, made: float, name="EW") -> BenchmarkCurve:
    n = len(report.equity_dates)
    values = tuple(100.0 * (1 + made * i / (n - 1)) for i in range(n))
    return BenchmarkCurve(name=name, spec=name.lower(), dates=report.equity_dates, values=values)


def _summary(report=None, *, n_tries=1, n_checks=1, names=-0.5, market=-0.5, spec=SPEC, **more):
    report = report or _report()
    flow = Flow(lineage=SimpleNamespace(), rule=RuleInside(spec=spec, meaning="m"))  # type: ignore[arg-type]
    holding = Holding(
        names=None if names is None else _held(report, names),
        market=None if market is None else _held(report, market, "SPY.US"),
    )
    check = TestCheck(n_checks=n_checks, n_tries=n_tries)
    return flow_result(report, flow=flow, check=check, holding=holding, **more)


def test_the_luck_bar_of_20_checks_on_5_years_is_about_085():
    """The number REQ-FLOW-HONEST-11 names."""
    luck = _summary(n_tries=20).luck
    assert luck.luck_sharpe == pytest.approx(0.85, abs=0.03)
    assert luck.luck_sharpe == pytest.approx(expected_max_sharpe(20, 1 / 5))
    assert luck.sharpe == pytest.approx(1.0)


@pytest.mark.parametrize(("sharpe", "code"), [(0.7, "within_luck"), (1.0, "beats_luck")])
def test_a_result_is_judged_against_luck_after_its_tries(sharpe, code):
    result = _summary(_report(sharpe=sharpe), n_tries=20, n_checks=3)
    assert result.verdict.code == code
    if code == "within_luck":
        assert "20 rules with no skill would show one this good" in result.verdict.message
    else:
        assert "Checks so far: 3. This is not proof." in result.verdict.message


def test_more_checks_turn_the_same_result_into_luck():
    verdicts = [_summary(_report(sharpe=0.9), n_tries=n).verdict.code for n in (1, 5, 45)]
    assert verdicts == ["beats_luck", "beats_luck", "within_luck"]


def test_the_first_check_already_has_a_bar():
    """One try alone has a luck bar of zero, so two are counted at least."""
    luck = _summary(n_tries=1).luck
    assert luck.tries == 2
    assert luck.luck_sharpe > 0


def test_less_than_holding_comes_before_luck():
    result = _summary(_report(sharpe=3.0), names=99.0)
    assert result.verdict.code == "worse_than_names"
    assert result.verdict.message == (
        "This made less than simply holding the same stocks. That is common for a first idea."
    )
    assert result.next.code == "change_one"
    assert _summary(market=99.0).verdict.message.startswith(
        "This made less than simply holding SPY.US."
    )


@pytest.mark.parametrize(
    ("years", "n_trades", "judged", "step"),
    [
        (5.0, 29, False, "loosen"),
        (5.0, 30, True, "lab"),
        (0.9, 64, False, "longer"),
        (1.05, 64, True, "lab"),
    ],
)
def test_under_30_trades_or_a_year_is_not_judged(years, n_trades, judged, step):
    result = _summary(_report(years=years, n_trades=n_trades, sharpe=3.0))
    assert result.judged is judged
    assert result.next.code == step
    yearly = [(c.yearly, c.sharpe) for c in result.comparisons]
    if judged:
        assert all(v is not None for pair in yearly for v in pair)
    else:
        assert result.verdict.code == "too_few"
        assert result.verdict.message.startswith("Too few trades to judge.")
        assert result.luck is None
        assert yearly == [(None, None), (None, None)]
    # what it made, its worst drop and its trades always show
    assert None not in (result.made, result.worst_drop)
    assert result.n_trades == n_trades


def test_both_comparisons_stand_beside_the_result():
    """REQ-FLOW-HONEST-12."""
    result = _summary(names=0.3, market=0.2)
    assert [(c.kind, c.name) for c in result.comparisons] == [("names", "EW"), ("market", "SPY.US")]
    assert [c.made for c in result.comparisons] == pytest.approx([0.3, 0.2])
    stamps = [p.timestamp for p in result.equity]
    for other in result.comparisons:
        assert [p.timestamp for p in other.equity] == stamps


def test_every_curve_names_its_currency():
    """The curves start at the strategy's own value, so all are in the
    currency its stocks are priced in. Unknown or mixed says null."""
    result = _summary(names=0.3, market=0.2, currency="GBX")
    assert result.currency == "GBX"
    assert [c.currency for c in result.comparisons] == ["GBX", "GBX"]
    assert _summary().currency is None


def test_a_test_without_costs_is_told_to_turn_them_on():
    result = _summary(_report(sharpe=3.0), costs_off=True)
    assert (result.verdict.code, result.next.code) == ("costs_off", "costs_on")


def test_nothing_to_compare_with():
    result = _summary(names=None, market=None)
    assert (result.verdict.code, result.next.code) == ("no_comparison", "prices")


def test_no_trades():
    result = _summary(_report(n_trades=0, n_open=0))
    assert (result.verdict.code, result.next.code) == ("no_trades", "loosen")


def test_it_says_how_many_numbers_can_be_tuned_and_the_last_day():
    """REQ-FLOW-HONEST-5."""
    result = _summary(n_checks=3)
    assert result.n_checks == 3
    assert result.tunable_numbers == tunable_numbers(SPEC)
    assert result.data_until == _days(5.0)[-1]


def test_within_luck_asks_for_a_reason_once():
    report = _report(sharpe=0.5)
    blank, told = (
        SPEC | {"hypothesis": ""},
        SPEC | {"hypothesis": "Winners keep winning for months"},
    )
    assert _summary(report, n_tries=20, spec=blank).next.code == "write_why"
    assert _summary(report, n_tries=20, spec=told).next.code == "new_idea"


@pytest.mark.parametrize(
    ("more", "step"),
    [
        ({"survived": True}, "trial"),
        ({"survived": False}, "change_one"),
        ({"survived": True, "on_trial": True}, "follow"),
    ],
)
def test_a_lab_run_leads_on_to_the_trial(more, step):
    assert _summary(_report(sharpe=3.0), **more).next.code == step


def test_a_lab_run_that_held_up_but_is_not_better_than_holding_does_not():
    assert _summary(names=99.0, survived=True).next.code == "change_one"
    assert _summary(_report(n_trades=3), survived=True).next.code == "loosen"


def test_the_newest_trades_come_first():
    def trip(i: int, is_open: bool = False) -> RoundTrip:
        at = datetime(2020, 1, 1) + timedelta(days=i)
        return RoundTrip(
            ticker="UP.US",
            strategy_key="0",
            entry_ts=at,
            exit_ts=at + timedelta(days=1),
            qty=1.0,
            entry_px=1.0,
            exit_px=1.1,
            pnl=0.1,
            return_pct=0.1,
            bars_held=1,
            fees=0.0,
            slippage_cost=0.0,
            mae_pct=None,
            mfe_pct=None,
            is_open=is_open,
        )

    trades = _summary(_report(trades=[*(trip(i) for i in range(80)), trip(80, True)])).trades
    assert len(trades) == MAX_TRADES
    assert trades[0].sold is None
    assert trades[0].bought > trades[1].bought
    assert trades[1].sold is not None


def _trip(ticker: str, bought: int, sold: int | None) -> RoundTrip:
    """A trade by the days it was bought and sold on, ``None`` for still held."""
    start = datetime(2020, 1, 1)
    return RoundTrip(
        ticker=ticker,
        strategy_key="0",
        entry_ts=start + timedelta(days=bought),
        exit_ts=start + timedelta(days=99 if sold is None else sold),
        qty=1.0,
        entry_px=1.0,
        exit_px=1.1,
        pnl=0.1,
        return_pct=0.1,
        bars_held=1,
        fees=0.0,
        slippage_cost=0.0,
        mae_pct=None,
        mfe_pct=None,
        is_open=sold is None,
    )


def test_a_trade_keeps_what_was_held_when_it_was_decided():
    """REQ-FLOW-TRACE-2: "Why did it buy this?" says the places the test had."""
    trades = _summary(
        _report(
            trades=[
                _trip("GONE.US", 1, 4),
                _trip("KEPT.US", 2, None),
                _trip("LEFT.US", 3, 5),  # sold on the decision that bought NEW.US
                _trip("NEW.US", 5, 9),
                _trip("BESIDE.US", 5, None),  # bought on the same decision
                _trip("LATER.US", 6, None),
            ]
        )
    ).trades
    book = next(t.book for t in trades if t.ticker == "NEW.US")
    assert book is not None
    assert book.held == ["KEPT.US", "LEFT.US"]
    assert book.sold == ["LEFT.US"]


def test_no_sentence_gives_a_chance_that_it_is_luck():
    texts = [*_VERDICTS.values(), *(t for pair in _NEXT.values() for t in pair)]
    for text in texts:
        assert not re.search(r"%|percent|chance|probability", text), text


def test_a_benchmark_keeps_its_plain_figures_without_a_judgement():
    figures = {
        name: 0.1
        for name, field in BenchmarkStatsView.model_fields.items()
        if name not in ("name", "spec", "n_obs", "members", "excluded")
    }
    bench = unjudged_benchmark(BenchmarkStatsView(name="EW", spec="ew", n_obs=9, **figures))
    assert bench.benchmark_max_dd == 0.1
    assert bench.excess_cagr is bench.benchmark_cagr is bench.benchmark_sharpe is None

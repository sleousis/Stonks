"""The honest summary of a rule strategy's result (REQ-FLOW-HONEST-5, -10,
-11, -12 and REQ-FLOW-TEST-8, -9).

A backtest, a lab run and later the quick test all lead with the same
:class:`FlowResultView`: one verdict sentence, the curve beside holding the
same stocks and beside buy and hold, three figures, the trades, how often the
strategy was checked, and one next step. It is made here, so the console, the
API, MCP and a tear sheet say the same thing.

The verdict asks, in this order:

1. Did it trade, and often enough? Under :data:`MIN_TRADES` finished trades
   or under a year there is nothing to judge, and no yearly or ratio figure is
   given.
2. Were costs on, and was there something to compare with?
3. Did it make less than holding?
4. Does its Sharpe beat the best one that as many tries with no skill would
   show on the same number of days? That bar is
   :func:`stonks.stats.sharpe.expected_max_sharpe`, with the spread pure noise
   has over those days. It takes the tries as unrelated and counts at least
   two, because one try alone has a bar of zero, which any rising market
   passes. It is never turned into a chance in percent.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.fair_tests import Flow, TestCheck
from stonks.app.lab_outcome import curve_points
from stonks.app.lab_views import BenchmarkStatsView, EquityPoint
from stonks.app.serialize import FiniteFloat, UtcDatetime, finite
from stonks.backtest import metrics
from stonks.backtest.benchmark import EQUAL_WEIGHT, BenchmarkCurve, benchmark_curve
from stonks.core.interval import Interval
from stonks.lab.governance import MIN_HYPOTHESIS_CHARS
from stonks.stats.sharpe import expected_max_sharpe
from stonks.strategies.rules.tunable import tunable_numbers

__all__ = [
    "MIN_TRADES",
    "FlowComparison",
    "FlowLuck",
    "FlowNext",
    "FlowResultView",
    "FlowTrade",
    "FlowVerdict",
    "Holding",
    "enough_to_judge",
    "flow_result",
    "holding_curves",
    "report_judged",
    "unjudged",
    "unjudged_benchmark",
]

#: Finished trades a judgement needs (ours to tune).
MIN_TRADES = 30
#: Days a judgement needs. A year of trading days starts and ends a few days
#: inside the calendar year, so a week is let go.
MIN_DAYS = 365 - 7
#: Fewest tries the luck bar counts.
MIN_TRIES = 2
#: Newest trades a summary carries.
MAX_TRADES = 50

VerdictCode = Literal[
    "no_trades",
    "too_few",
    "costs_off",
    "no_comparison",
    "worse_than_names",
    "worse_than_market",
    "within_luck",
    "beats_luck",
]
NextCode = Literal[
    "loosen",
    "longer",
    "costs_on",
    "prices",
    "change_one",
    "write_why",
    "new_idea",
    "lab",
    "trial",
    "follow",
]

_VERDICTS: dict[str, str] = {
    "no_trades": "It never traded, so there is nothing to judge.",
    "too_few": "Too few trades to judge. Finished: {n}. Months tested: {months}. A fair answer "
    "needs at least {min_trades} trades over a year or more.",
    "costs_off": "This test ran without trading costs, so it looks better than it would be.",
    "no_comparison": "There were no prices to compare it with holding the same stocks.",
    "worse_than_names": "This made less than simply holding the same stocks. That is common for a "
    "first idea.",
    "worse_than_market": "This made less than simply holding {name}. That is common for a first "
    "idea.",
    "within_luck": "Better than holding, but {tries} rules with no skill would show one this good. "
    "This is probably luck.",
    "beats_luck": "Better than holding and better than luck would explain. Checks so far: "
    "{checks}. This is not proof.",
}
_NEXT: dict[str, tuple[str, str]] = {
    "loosen": (
        "Loosen your strictest buy rule and test again.",
        "More trades give a fairer answer.",
    ),
    "longer": ("Test a longer period.", "Less than a year says very little."),
    "costs_on": ("Test again with costs on.", "Every real trade costs money."),
    "prices": (
        "Pick stocks with prices on the first day.",
        "Without them nothing can be compared.",
    ),
    "change_one": (
        "Change one thing and test again.",
        "With one change at a time you see what helped.",
    ),
    "write_why": (
        "Write down why it should work, or stop here.",
        "A reason you can name is the best guard against luck.",
    ),
    "new_idea": (
        "Stop here, or start a different idea.",
        "More versions of this one only make a lucky result likelier.",
    ),
    "lab": ("Run the lab.", "Its robustness tests try to break the result."),
    "trial": (
        "Put it on trial.",
        "Stonks then tests it on paper at every trading run, with no real money.",
    ),
    "follow": ("Follow it.", "It is on trial, and its signals come to you when you follow it."),
}


class FlowVerdict(BaseModel):
    """One sentence, as a code with its values (to say it in another
    language) and in English."""

    code: VerdictCode
    params: dict[str, str | int | float] = Field(default_factory=dict)
    message: str


class FlowNext(BaseModel):
    """The one next step, and why."""

    code: NextCode
    message: str
    reason: str


class FlowComparison(BaseModel):
    """What holding made over the same days. Holding is shown without
    trading costs, which favours it a little."""

    kind: Literal["names", "market"] = Field(
        description="names: equal parts of the tested stocks, bought once. market: the benchmark."
    )
    name: str = Field(description="The benchmark's ticker, or EW for the tested stocks.")
    made: FiniteFloat
    worst_drop: FiniteFloat
    yearly: FiniteFloat = Field(description="Null when the result has too few trades to judge.")
    sharpe: FiniteFloat = Field(description="Null when the result has too few trades to judge.")
    sortino: FiniteFloat = Field(description="Null when the result has too few trades to judge.")
    calmar: FiniteFloat = Field(description="Null when the result has too few trades to judge.")
    equity: list[EquityPoint]
    currency: str | None = Field(
        default=None,
        description="The currency of the curves: the one the test kept its money in, such as USD, "
        "or GBP for London shares. Results kept from before 2026-12-29 may say GBX (pence). Null "
        "when a stock's currency is not known.",
    )


class FlowLuck(BaseModel):
    """The Sharpe of the strategy beside the best one that ``tries``
    strategies with no skill would show on as many days. The tries are taken
    as unrelated."""

    sharpe: float
    luck_sharpe: float
    tries: int


class TradeBookView(BaseModel):
    """What the test held when it decided to buy: the places the buy had."""

    held: list[str] = Field(
        description="The names held as that day began, the ones sold on it included."
    )
    sold: list[str] = Field(description="Of those, the ones the same decision sold.")


class FlowTrade(BaseModel):
    ticker: str
    bought: UtcDatetime
    sold: UtcDatetime | None = Field(description="Null while it is still held.")
    return_pct: FiniteFloat
    book: TradeBookView | None = Field(
        default=None,
        description="What it held when it decided to buy this. Null in a result made before "
        "Stonks kept it.",
    )


class FlowResultView(BaseModel):
    verdict: FlowVerdict
    next: FlowNext
    judged: bool = Field(
        description="False when it has under 30 finished trades or under a year. Yearly return, "
        "Sharpe and win rate are then null everywhere in the result."
    )
    made: FiniteFloat
    worst_drop: FiniteFloat
    yearly: FiniteFloat = Field(description="Null when it has too few trades to judge.")
    sharpe: FiniteFloat = Field(description="Null when it has too few trades to judge.")
    sortino: FiniteFloat = Field(description="Null when it has too few trades to judge.")
    calmar: FiniteFloat = Field(description="Null when it has too few trades to judge.")
    n_trades: int = Field(description="Finished trades.")
    n_open: int = Field(description="Trades still held on the last day.")
    equity: list[EquityPoint] = Field(description="The value over time, at most 250 points.")
    comparisons: list[FlowComparison]
    trades: list[FlowTrade] = Field(description="The newest 50 trades, newest first.")
    n_checks: int = Field(description="How often this strategy was checked, this time included.")
    tunable_numbers: int = Field(description="How many numbers of the rules can be tuned.")
    data_until: date | None = Field(description="The last day the result read.")
    luck: FlowLuck | None = Field(description="Null when there is nothing to judge.")
    currency: str | None = Field(
        default=None,
        description="The currency of the curves: the one the test kept its money in, such as USD, "
        "or GBP for London shares. Results kept from before 2026-12-29 may say GBX (pence). Null "
        "when a stock's currency is not known.",
    )


@dataclass(frozen=True)
class Holding:
    """The two curves a flow result stands next to."""

    names: BenchmarkCurve | None = None
    market: BenchmarkCurve | None = None


def holding_curves(
    lake: Any,
    report: Any,
    *,
    universe: Sequence[str],
    interval: Interval,
    market: str,
) -> Holding:
    """Holding the tested stocks in equal parts, and buy and hold of the
    benchmark the report has (``market`` when it has none), on the report's
    own days."""
    dates = report.equity_dates
    start = report.equity_curve[0] if report.equity_curve else 1.0

    def curve(spec: str) -> BenchmarkCurve | None:
        return benchmark_curve(
            lake,
            spec,
            dates,
            universe=universe,
            interval=interval,
            initial_value=start,
            currency=report.currency,
        )

    bench = getattr(report, "benchmark", None)
    held = bench.curve if bench is not None else curve(market)
    if held is not None and held.name == EQUAL_WEIGHT:
        return Holding(names=held)
    return Holding(names=curve("ew"), market=held)


def enough_to_judge(n_trades: int, start: date | None, end: date | None) -> bool:
    """REQ-FLOW-HONEST-10."""
    return (
        n_trades >= MIN_TRADES
        and start is not None
        and end is not None
        and (_day(end) - _day(start)).days >= MIN_DAYS
    )


def report_judged(report: Any) -> bool:
    """:func:`enough_to_judge` of a backtest report."""
    dates = report.equity_dates
    n = report.trade_stats.n_trades
    return bool(dates) and enough_to_judge(n, dates[0], dates[-1])


def flow_result(
    report: Any,
    *,
    flow: Flow,
    check: TestCheck,
    holding: Holding,
    costs_off: bool = False,
    survived: bool | None = None,
    on_trial: bool = False,
    currency: str | None = None,
) -> FlowResultView:
    """The summary of ``report``. ``survived`` is the verdict of a lab run's
    robustness tests, ``None`` for a backtest. ``currency`` is the unit of
    every curve (``BacktestReport.currency``): holding
    starts at the strategy's own first value."""
    stats = report.trade_stats
    dates = list(report.equity_dates)
    first, last = (_day(dates[0]), _day(dates[-1])) if dates else (None, None)
    judged = report_judged(report)
    comparisons = _comparisons(holding, judged, report.periods_per_year, currency)
    luck = _luck(report, check.n_tries) if judged else None
    verdict = _verdict(
        report, luck=luck, comparisons=comparisons, check=check, costs_off=costs_off, judged=judged
    )
    return FlowResultView(
        verdict=verdict,
        next=_next(
            verdict.code,
            long_enough=first is not None and last is not None and (last - first).days >= MIN_DAYS,
            reason_written=len(str(flow.rule.spec.get("hypothesis") or "").strip())
            >= MIN_HYPOTHESIS_CHARS,
            survived=survived,
            on_trial=on_trial,
        ),
        judged=judged,
        made=finite(report.final_return),
        worst_drop=finite(report.max_drawdown),
        yearly=finite(report.cagr) if judged else None,
        sharpe=finite(report.sharpe) if judged else None,
        sortino=finite(report.sortino) if judged else None,
        calmar=finite(report.calmar) if judged else None,
        n_trades=stats.n_trades,
        n_open=stats.n_open,
        equity=curve_points(dates, report.equity_curve) if len(dates) > 1 else [],
        comparisons=comparisons,
        trades=[
            FlowTrade(
                ticker=t.ticker,
                bought=t.entry_ts,
                sold=None if t.is_open else t.exit_ts,
                return_pct=finite(t.return_pct),
                book=_book(t, report.trades),
            )
            for t in sorted(report.trades, key=lambda t: t.entry_ts, reverse=True)[:MAX_TRADES]
        ],
        n_checks=check.n_checks,
        tunable_numbers=tunable_numbers(flow.rule.spec),
        data_until=last,
        luck=luck,
        currency=currency,
    )


def _book(trade: Any, trades: Sequence[Any]) -> TradeBookView:
    """The names held at the decision ``trade`` came from. Every order of one
    decision fills at the same open, so a name sold as this one was bought
    left on the same decision and freed its place."""
    at = trade.entry_ts
    held = {t.ticker for t in trades if t.entry_ts < at and (t.is_open or t.exit_ts >= at)}
    kept = {t.ticker for t in trades if t.entry_ts < at and (t.is_open or t.exit_ts > at)}
    return TradeBookView(held=sorted(held), sold=sorted(held - kept))


def unjudged(result: Any) -> Any:
    """``result`` (a ``BacktestResult``) without the figures a few trades
    cannot support (REQ-FLOW-HONEST-10)."""
    stats = result.trade_stats
    return result.model_copy(
        update={
            "cagr": None,
            "sharpe": None,
            "sortino": None,
            "calmar": None,
            "fitness": None,
            "trade_stats": stats.model_copy(update={"win_rate": None}) if stats else None,
            "benchmark": unjudged_benchmark(result.benchmark),
            "fill_sources": (
                sources.model_copy(
                    update={"bar_only": sources.bar_only.model_copy(update={"sharpe": None})}
                )
                if (sources := result.fill_sources) is not None
                else None
            ),
        }
    )


def unjudged_benchmark(bench: BenchmarkStatsView | None) -> BenchmarkStatsView | None:
    """The comparison without its yearly and ratio figures."""
    if bench is None:
        return None
    yearly = (
        "benchmark_cagr",
        "excess_cagr",
        "benchmark_sharpe",
        "alpha_annual",
        "alpha_tstat",
        "residual_sharpe",
        "tracking_error",
        "information_ratio",
    )
    return bench.model_copy(update=dict.fromkeys(yearly))


def _comparisons(
    holding: Holding, judged: bool, per_year: float, currency: str | None
) -> list[FlowComparison]:
    def ratio(value: float) -> float | None:
        return finite(value) if judged else None

    out = []
    kinds: tuple[tuple[Literal["names", "market"], BenchmarkCurve | None], ...] = (
        ("names", holding.names),
        ("market", holding.market),
    )
    for kind, curve in kinds:
        if curve is None or len(curve.values) < 2:
            continue
        values = list(curve.values)
        returns = metrics.bar_returns(values)
        worst = metrics.max_drawdown(values)
        yearly = metrics.cagr(values[0], values[-1], metrics.years_spanned(curve.dates))
        out.append(
            FlowComparison(
                kind=kind,
                name=curve.name,
                made=finite(values[-1] / values[0] - 1.0) if values[0] else None,
                worst_drop=finite(worst),
                yearly=ratio(yearly),
                sharpe=ratio(metrics.sharpe(returns, per_year)),
                sortino=ratio(metrics.sortino(returns, per_year)),
                calmar=ratio(metrics.calmar(yearly, worst)),
                equity=curve_points(curve.dates, values),
                currency=currency,
            )
        )
    return out


def _luck(report: Any, n_tries: int) -> FlowLuck | None:
    """The luck bar over the report's own days, yearly like its Sharpe."""
    sharpe, n = finite(report.sharpe), len(report.equity_curve) - 1
    if sharpe is None or n < 1:
        return None
    tries = max(MIN_TRIES, n_tries)
    return FlowLuck(
        sharpe=sharpe,
        luck_sharpe=expected_max_sharpe(tries, report.periods_per_year / n),
        tries=tries,
    )


def _verdict(
    report: Any,
    *,
    luck: FlowLuck | None,
    comparisons: Sequence[FlowComparison],
    check: TestCheck,
    costs_off: bool,
    judged: bool,
) -> FlowVerdict:
    stats = report.trade_stats
    if stats.n_trades + stats.n_open == 0:
        return _say("no_trades")
    if not judged:
        dates = report.equity_dates
        days = (_day(dates[-1]) - _day(dates[0])).days if dates else 0
        return _say(
            "too_few",
            n=stats.n_trades,
            months=max(1, round(days / 30.44)),
            min_trades=MIN_TRADES,
        )
    if costs_off:
        return _say("costs_off")
    made = finite(report.final_return)
    if not comparisons or made is None or luck is None:
        return _say("no_comparison")
    for other in comparisons:
        if other.made is not None and made < other.made:
            if other.kind == "names":
                return _say("worse_than_names")
            return _say("worse_than_market", name=other.name)
    if luck.sharpe <= luck.luck_sharpe or math.isclose(luck.sharpe, luck.luck_sharpe):
        return _say("within_luck", tries=luck.tries)
    return _say("beats_luck", checks=check.n_checks)


def _next(
    code: VerdictCode,
    *,
    long_enough: bool,
    reason_written: bool,
    survived: bool | None,
    on_trial: bool,
) -> FlowNext:
    if on_trial:
        return _step("follow")
    if code == "no_trades":
        return _step("loosen")
    if code == "too_few":
        return _step("loosen" if long_enough else "longer")
    if code == "costs_off":
        return _step("costs_on")
    if code == "no_comparison":
        return _step("prices")
    if code in ("worse_than_names", "worse_than_market") or survived is False:
        return _step("change_one")
    if code == "within_luck":
        return _step("new_idea" if reason_written else "write_why")
    return _step("lab" if survived is None else "trial")


def _say(code: VerdictCode, **params: str | int | float) -> FlowVerdict:
    return FlowVerdict(code=code, params=params, message=_VERDICTS[code].format(**params))


def _step(code: NextCode) -> FlowNext:
    message, reason = _NEXT[code]
    return FlowNext(code=code, message=message, reason=reason)


def _day(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value

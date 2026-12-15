"""A backtest that trades nothing says why (REQ-LAB-RUN-20, REQ-LAB-RUN-21).

The 2026-12-09 shootout: seven catalog strategies finished "succeeded"
with no trade and no word. Each cause is reproduced here on a small lake:
names outside the universe (dual_momentum and the single-ticker pattern
strategies), bars of an interval the lake lacks (the pattern strategies
read 1h bars by default), an empty data table (earnings_drift), a model
never fitted (learning_ranker), and the generic short history, no signal,
no order and no fill cases. A plain backtest also reads the history
before its window (no separate warm-up load), point in time (P12).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import pytest

from stonks.app import lab as app_lab
from stonks.app.errors import ValidationError
from stonks.app.lab import BacktestRequest
from stonks.backtest.no_trades import NO_TRADE_MESSAGES, NoTradeReason, refusal
from stonks.config import Settings
from stonks.core.interval import Interval
from stonks.core.types import Order, Portfolio
from stonks.store.lake import DuckDBLake
from stonks.strategies._common import LakeBarCaches
from stonks.strategies.base import BaseStrategy
from stonks.strategies.examples.dual_momentum import DualMomentum
from stonks.strategies.examples.earnings_drift import EarningsDrift
from stonks.strategies.examples.flag_pennant import FlagPennantStrategy
from stonks.strategies.examples.intramarket_difference import IntramarketDifferenceStrategy
from stonks.strategies.examples.learning_ranker import LearningRanker

DAYS = pd.bdate_range("2023-01-02", "2024-06-28")
START, END = date(2024, 1, 2), date(2024, 6, 28)
MEMBERS = ["A.US", "B.US", "C.US"]
ETFS = ["SPY.US", "EFA.US", "BIL.US", "AGG.US"]
CRYPTO = ["BTC-USD.CC", "ETH-USD.CC"]


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    lk = DuckDBLake(tmp_path_factory.mktemp("nt") / "lake.duckdb")
    lk.migrate()
    rng = np.random.default_rng(3)
    rows = []
    for t in MEMBERS + ETFS + CRYPTO:
        drift = 0.0001 if t == "BIL.US" else 0.001
        closes = 100 * np.exp(np.cumsum(rng.normal(drift, 0.02, len(DAYS))))
        rows += [
            {
                "ticker": t,
                "date": d.date(),
                "open": c,
                "high": c * 1.01,
                "low": c * 0.99,
                "close": c,
                "adj_close": c,
                "volume": 1e6,
            }
            for d, c in zip(DAYS, closes, strict=True)
        ]
    lk.upsert_prices(pd.DataFrame(rows))
    lk.upsert_universe_membership(
        pd.DataFrame(
            [{"universe_id": "idx", "ticker": t, "start_date": date(2020, 1, 1)} for t in MEMBERS]
        )
    )
    yield lk
    lk.close()


def _request(universe: Sequence[str] = (), universe_id: str | None = None) -> BacktestRequest:
    return BacktestRequest(
        strategy={"strategy_id": "x"},
        universe=list(universe),
        universe_id=universe_id,
        start=START,
        end=END,
        benchmark="none",
    )


def _run(strategy: Any, lake: DuckDBLake, **kw: Any):
    request = _request(**kw)
    report, interval = app_lab.backtest_report(Settings(), strategy, request, lake)
    return report, app_lab.backtest_result(report, interval, request)


def _reason(result) -> NoTradeReason:
    assert result.no_trades is not None, "a backtest with no fill must say why"
    return result.no_trades


# ---- the seven catalog strategies of the shootout -------------------------------


def test_dual_momentum_on_index_members_names_its_etfs(lake):
    _, result = _run(DualMomentum({}), lake, universe_id="idx")
    reason = _reason(result)
    assert reason.code == "outside_universe"
    assert "SPY.US" in reason.message and "AGG.US" in reason.message


def test_dual_momentum_on_its_own_etfs_trades(lake):
    report, result = _run(DualMomentum({}), lake, universe=ETFS)
    assert report.trades, "it holds an ETF once its 12-month window is filled"
    assert result.no_trades is None


@pytest.mark.parametrize(
    "cls", [FlagPennantStrategy, IntramarketDifferenceStrategy], ids=lambda c: c.id
)
def test_single_ticker_strategies_on_index_members_name_their_ticker(lake, cls):
    _, result = _run(cls({}), lake, universe_id="idx")
    reason = _reason(result)
    assert reason.code == "outside_universe"
    assert cls({}).params["ticker"] in reason.message


def test_a_strategy_reading_1h_bars_the_lake_lacks_says_so(lake):
    """The pattern strategies default to 1h bars: on a lake with daily
    bars only they read nothing."""
    _, result = _run(FlagPennantStrategy({}), lake, universe=["BTC-USD.CC"])
    reason = _reason(result)
    assert reason.code == "no_bars"
    assert reason.params["interval"] == "1h"
    assert "BTC-USD.CC" in reason.message


def test_intramarket_difference_on_daily_bars_of_its_own_ticker_trades(lake):
    strategy = IntramarketDifferenceStrategy({"interval": "1d", "atr_lookback": 24})
    report, result = _run(strategy, lake, universe=["ETH-USD.CC"])
    assert report.trades
    assert result.no_trades is None


def test_earnings_drift_with_an_empty_calendar_names_the_table(lake):
    _, result = _run(EarningsDrift({}), lake, universe_id="idx")
    reason = _reason(result)
    assert reason.code == "missing_data"
    assert reason.params["table"] == "earnings_calendar"


def test_earnings_drift_with_too_few_reports_says_how_many_ranked(tmp_path):
    lk = DuckDBLake(tmp_path / "e.duckdb")
    lk.migrate()
    days = pd.bdate_range("2024-01-02", "2024-03-29")
    lk.upsert_prices(
        pd.DataFrame(
            [
                {"ticker": "A.US", "date": d.date(), "open": 10.0, "high": 10.0}
                | {"low": 10.0, "close": 10.0, "adj_close": 10.0, "volume": 1e6}
                for d in days
            ]
        )
    )
    frame = pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "period_end": date(2023, 12, 31),
                "report_date": date(2024, 2, 1),
                "before_after_market": "after",
                "currency": "USD",
                "eps_estimate": 1.0,
                "eps_actual": 1.5,
                "eps_difference": 0.5,
                "surprise_percent": None,
                "source": "t",
                "updated_at": datetime(2024, 3, 1),
            }
        ]
    )
    lk.con.register("_e", frame)
    lk.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    lk.con.unregister("_e")
    request = BacktestRequest(
        strategy={"strategy_id": "x"},
        universe=["A.US"],
        start=date(2024, 1, 2),
        end=date(2024, 3, 29),
        benchmark="none",
    )
    report, interval = app_lab.backtest_report(Settings(), EarningsDrift({}), request, lk)
    reason = _reason(app_lab.backtest_result(report, interval, request))
    assert reason.code == "earnings_unranked"
    assert reason.params["reports"] == 1
    assert reason.params["ranked"] == 0
    lk.close()


def test_an_unfitted_model_says_it_was_never_fitted(lake):
    _, result = _run(LearningRanker({}), lake, universe_id="idx")
    reason = _reason(result)
    assert reason.code == "not_fitted"
    assert "learning_ranker" in reason.message


# ---- refused before a job starts ------------------------------------------------


def test_refusal_names_an_unfitted_model():
    reason = refusal(LearningRanker({}), MEMBERS)
    assert reason is not None and reason.code == "not_fitted"


def test_refusal_names_tickers_outside_the_universe():
    reason = refusal(DualMomentum({}), MEMBERS)
    assert reason is not None and reason.code == "outside_universe"
    assert refusal(DualMomentum({}), [*MEMBERS, "SPY.US"]) is None


def test_refusal_lets_a_universe_strategy_through():
    assert refusal(_Never({}), MEMBERS) is None


def test_the_service_refuses_an_untradeable_backtest(lake):
    with pytest.raises(ValidationError, match="never fitted"):
        app_lab.refuse_untradeable(LearningRanker({}), _request(universe=MEMBERS), lake)
    with pytest.raises(ValidationError, match=r"SPY\.US"):
        app_lab.refuse_untradeable(DualMomentum({}), _request(universe_id="idx"), lake)
    app_lab.refuse_untradeable(DualMomentum({}), _request(universe=ETFS), lake)


# ---- the generic reasons --------------------------------------------------------


class _Never(BaseStrategy):
    id = "never"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        return None

    def decide(self, my_picks, portfolio, prices, as_of) -> list[Order]:
        return []


class _Hungry(_Never):
    id = "hungry"
    required_history_bars = 5000


class _Silent(_Never):
    """Signals every day, places no order."""

    id = "silent"

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        return 1.0


class _LastDay(_Silent):
    """Orders only on the last bar, which leaves no bar to fill in."""

    id = "last_day"

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        if pd.Timestamp(as_of).date() != END:
            return []
        return [
            Order(
                client_id=f"last:{t}",
                ticker=t,
                side="buy",
                quantity=1.0,
                order_type="market",
                strategy_id=self.id,
            )
            for _, t in my_picks
        ]


def test_no_signal_says_how_many_days_and_names(lake):
    _, result = _run(_Never({}), lake, universe=MEMBERS)
    reason = _reason(result)
    assert reason.code == "no_signals"
    assert reason.params["names"] == 3
    assert reason.params["days"] == len(pd.bdate_range(START, END))


def test_short_history_says_how_much_it_needs(lake):
    _, result = _run(_Hungry({}), lake, universe=MEMBERS)
    reason = _reason(result)
    assert reason.code == "short_history"
    assert reason.params["required"] == 5000
    assert reason.params["available"] == len(DAYS)


def test_signals_without_orders_say_so(lake):
    _, result = _run(_Silent({}), lake, universe=MEMBERS)
    reason = _reason(result)
    assert reason.code == "no_orders"
    assert reason.params["signal_days"] > 0


def test_orders_that_never_fill_say_so(lake):
    _, result = _run(_LastDay({}), lake, universe=MEMBERS)
    reason = _reason(result)
    assert reason.code == "no_fills"
    assert reason.params["orders"] == 3


def test_a_backtest_that_trades_carries_no_reason(lake):
    from stonks.strategies.examples.buy_and_hold import BuyAndHold

    report, result = _run(BuyAndHold({"ticker": "A.US"}), lake, universe=MEMBERS)
    assert report.no_trades is None and result.no_trades is None


def test_every_code_has_a_message():
    from typing import get_args

    from stonks.backtest.no_trades import NoTradeCode

    assert set(NO_TRADE_MESSAGES) == set(get_args(NoTradeCode))


# ---- history before the window (step 4: no separate warm-up needed) -------------


class _Lookback(_Never):
    """Records the bars it sees, buys A.US once it sees 200 of them."""

    id = "lookback"
    required_history_bars = 200
    seen: ClassVar[dict[date, tuple[int, date]]] = {}

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._caches = LakeBarCaches()

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if ticker != "A.US":
            return None
        bars = self._caches.for_lake(lake).last_n_bars(ticker, Interval.DAY_1, as_of, 200)
        day = pd.Timestamp(as_of).date()
        last = pd.Timestamp(bars["timestamp"].iloc[-1]).date()
        self.seen[day] = (len(bars), last)
        return 1.0 if len(bars) >= 200 else None

    def decide(self, my_picks, portfolio, prices, as_of) -> list[Order]:
        if not my_picks or portfolio.positions.get("A.US", 0.0) > 0:
            return []
        return [
            Order(
                client_id="lookback:A.US",
                ticker="A.US",
                side="buy",
                quantity=1.0,
                order_type="market",
                strategy_id=self.id,
            )
        ]


def test_history_before_the_window_is_read_without_trading_before_it(lake):
    _Lookback.seen = {}
    report, result = _run(_Lookback({}), lake, universe=MEMBERS)
    first = min(_Lookback.seen)
    assert first == START, "no decision is taken before the window"
    n, last = _Lookback.seen[first]
    assert n == 200, "the first decision already sees 200 bars from before the window"
    assert last == START, "and never a bar after the decision (P12)"
    assert all(last <= day for day, (_, last) in _Lookback.seen.items())
    assert report.trades and pd.Timestamp(report.trades[0].entry_ts).date() > START
    assert pd.Timestamp(report.equity_dates[0]).date() == START
    assert result.no_trades is None


def test_the_job_message_carries_the_reason(monkeypatch):
    reason = NoTradeReason("no_signals", {"strategy": "never", "days": 3, "names": 2})
    result = app_lab.BacktestResult(
        strategy_id="never",
        interval="1d",
        start=START,
        end=END,
        final_return=0.0,
        sharpe=0.0,
        max_drawdown=0.0,
        cagr=0.0,
        profit_factor=0.0,
        equity=[],
        no_trades=reason.view(),
    )
    service = object.__new__(app_lab.LabService)
    monkeypatch.setattr(app_lab.LabService, "run_backtest", lambda self, req, job=None: result)

    class Ctx:
        messages: ClassVar[list[str | None]] = []

        def progress(self, fraction: float, message: str | None = None) -> None:
            self.messages.append(message)

    ctx = Ctx()
    params = _request(universe=MEMBERS).model_dump(mode="json")
    assert service._handle_backtest(params, ctx) is result  # type: ignore[arg-type]
    assert ctx.messages[-1] == reason.message

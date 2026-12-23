"""The two strategies of Composer's public editor tutorial, against a
reference worked out by hand, and the same orders in a backtest and in the
trading run (REQ-LEAD-DRAW-1, REQ-LEAD-DRAW-2, REQ-LEAD-DRAW-4).

The tutorial (https://help.composer.trade/article/54-create-tutorial):

- **60/40**: 60% in two stock funds and 40% in two bond funds, in equal
  parts, traded back on the first trading day of each quarter.
- **Risk on, risk off**: while bonds (BND) rose more than cash (BIL) over 60
  days, hold the one of three funds that rose most over 90 days, else hold
  Treasuries (IEF). Asked once a quarter.

Every open equals the close before it, so an order sized at a quarter's last
close fills at that price on the next morning, and the reference needs
nothing but multiplication.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.costs import CostModelSettings
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.fills import ExecutionSettings
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.protocols import SurvivalReport
from stonks.core.types import Portfolio
from stonks.features.sessions import is_session
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.portfolio.lots import LotSettings
from stonks.production.risk import RiskPolicy
from stonks.production.tick import TickPlan, TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.fixed_mix import FixedMix
from stonks.strategies.examples.market_switch import MarketSwitch
from tests.fixtures.governance import seed_status

MIX = {"MDY.US": 0.30, "QQQ.US": 0.30, "IEF.US": 0.20, "TLT.US": 0.20}
RISK_ON = ("MDY.US", "QQQ.US", "EEM.US")
CASH = 100_000.0
START, END = date(2019, 1, 2), date(2023, 12, 29)

#: Each quarter's last session, read off the exchange calendar by hand:
#: whether bonds rose more than cash in that quarter, which fund led it, and
#: so what the switch holds until the next one.
QUARTERS: list[tuple[str, bool, str, str]] = [
    ("2018-12-31", True, "QQQ.US", "QQQ.US"),
    ("2019-03-29", True, "MDY.US", "MDY.US"),
    ("2019-06-28", True, "MDY.US", "MDY.US"),
    ("2019-09-30", False, "EEM.US", "IEF.US"),
    ("2019-12-31", True, "EEM.US", "EEM.US"),
    ("2020-03-31", False, "QQQ.US", "IEF.US"),
    ("2020-06-30", False, "QQQ.US", "IEF.US"),
    ("2020-09-30", True, "QQQ.US", "QQQ.US"),
    ("2020-12-31", True, "EEM.US", "EEM.US"),
    ("2021-03-31", False, "MDY.US", "IEF.US"),
    ("2021-06-30", True, "MDY.US", "MDY.US"),
    ("2021-09-30", True, "QQQ.US", "QQQ.US"),
    ("2021-12-31", True, "QQQ.US", "QQQ.US"),
    ("2022-03-31", False, "EEM.US", "IEF.US"),
    ("2022-06-30", False, "MDY.US", "IEF.US"),
    ("2022-09-30", False, "QQQ.US", "IEF.US"),
    ("2022-12-30", True, "EEM.US", "EEM.US"),
    ("2023-03-31", True, "QQQ.US", "QQQ.US"),
    ("2023-06-30", False, "QQQ.US", "IEF.US"),
    ("2023-09-29", True, "MDY.US", "MDY.US"),
    ("2023-12-29", True, "MDY.US", "MDY.US"),
]
ENDS = [date.fromisoformat(q[0]) for q in QUARTERS]
DAYS = [
    d
    for n in range((END - date(2018, 6, 1)).days + 1)
    if is_session(d := date(2018, 6, 1) + timedelta(n))
]


def _closes() -> dict[str, np.ndarray]:
    """Each fund's daily moves follow the table: the leader of a quarter
    gains 0.3% a day and the others nothing, bonds gain or lose 0.05% a day
    against cash that never moves. A small wave keeps every price moving."""
    quarter = [min(sum(d > e for e in ENDS), len(ENDS) - 1) for d in DAYS]
    moves = {t: np.zeros(len(DAYS)) for t in (*RISK_ON, "IEF.US", "TLT.US", "BND.US", "BIL.US")}
    for i, q in enumerate(quarter):
        _, bonds_win, leader, _ = QUARTERS[q]
        moves[leader][i] = 0.003
        moves["BND.US"][i] = 0.0005 if bonds_win else -0.0005
        moves["TLT.US"][i] = 0.0002
    waves = {"MDY.US": 0.02, "QQQ.US": 0.03, "EEM.US": 0.02, "IEF.US": 0.004, "TLT.US": 0.01}
    n = np.arange(len(DAYS))
    return {
        t: 100.0 * np.exp(np.cumsum(m) + waves.get(t, 0.0) * np.sin(n / (5.0 + k)))
        for k, (t, m) in enumerate(moves.items())
    }


CLOSES = _closes()


def _lake(path, closes=CLOSES, days=DAYS) -> DuckDBLake:
    lake = DuckDBLake(path)
    lake.migrate()
    for ticker, close in closes.items():
        opens = np.concatenate([close[:1], close[:-1]])
        lake.upsert_prices(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": days,
                    "open": opens,
                    "high": np.maximum(opens, close),
                    "low": np.minimum(opens, close),
                    "close": close,
                    "adj_close": close,
                    "volume": 1e9,
                }
            )
        )
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id=t, asset_class="equity") for t in closes])
    )
    return lake


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = _lake(tmp_path_factory.mktemp("lake") / "lake.duckdb")
    yield db
    db.close()


def _daily_positions(strategy, lake) -> dict[date, dict[str, float]]:
    """The shares held at the close of every day of the five years."""
    broker = SimulatedBroker(Portfolio(cash=CASH))
    Backtester(
        strategies=[strategy],
        broker=broker,
        lake=lake,
        config=BacktestConfig(
            start=START, end=END, universe=list(CLOSES), construction="single_winner"
        ),
    ).run()
    fills = sorted(broker.fills, key=lambda f: f.filled_at)
    held: dict[str, float] = {}
    out, k = {}, 0
    for day in (d for d in DAYS if d >= START):
        while k < len(fills) and fills[k].filled_at.date() <= day:
            f = fills[k]
            sign = 1.0 if f.side == "buy" else -1.0
            held[f.ticker] = held.get(f.ticker, 0.0) + sign * f.quantity
            k += 1
        out[day] = {t: q for t, q in held.items() if abs(q) > 1e-6}
    return out


def test_the_quarter_ends_typed_here_are_the_last_sessions():
    for end in ENDS:
        after = next(d for n in range(1, 9) if is_session(d := end + timedelta(days=n)))
        assert is_session(end) and (after.month - 1) // 3 != (end.month - 1) // 3


def test_the_60_40_mix_holds_the_reference_shares_on_every_day(lake):
    text = ", ".join(f"{t} {w * 100:g}%" for t, w in MIX.items())
    got = _daily_positions(FixedMix({"mix": text, "rhythm": "quarterly"}), lake)

    cash, shares, waiting = CASH, dict.fromkeys(MIX, 0.0), None
    for i, day in enumerate(DAYS):
        if day < START:
            continue
        if waiting is not None:  # this morning's open is last night's close
            cash -= sum((waiting[t] - shares[t]) * CLOSES[t][i - 1] for t in MIX)
            shares, waiting = waiting, None
        assert got[day] == pytest.approx({t: q for t, q in shares.items() if q}, rel=1e-6), day
        if day == START or day in ENDS:
            worth = cash + sum(shares[t] * CLOSES[t][i] for t in MIX)
            gaps = {t: weight * worth - shares[t] * CLOSES[t][i] for t, weight in MIX.items()}
            # changes below 0.5% of the book are not worth their cost
            gaps = {t: g for t, g in gaps.items() if abs(g) >= 0.005 * worth}
            buys = sum(g for g in gaps.values() if g > 0)
            sells = -sum(g for g in gaps.values() if g < 0)
            paid = min(1.0, (cash + sells) / buys) if buys else 1.0  # never on credit
            waiting = {
                t: shares[t]
                + gaps.get(t, 0.0) * (paid if gaps.get(t, 0.0) > 0 else 1.0) / CLOSES[t][i]
                for t in MIX
            }
    assert len(got) == 1258  # five years of sessions
    assert cash == pytest.approx(0.0, abs=0.02 * CASH)


def test_risk_on_risk_off_holds_the_reference_name_on_every_day(lake):
    switch = MarketSwitch(
        {
            "question": "rose_more",
            "watch": "BND.US",
            "compare_with": "BIL.US",
            "days": 60,
            "hold_when_yes": ", ".join(RISK_ON),
            "strongest": 1,
            "strongest_days": 90,
            "hold_when_no": "IEF.US",
            "rhythm": "quarterly",
        }
    )
    got = _daily_positions(switch, lake)
    assert got.pop(START) == {}  # decided at the first close, bought next morning
    for day, held in got.items():
        asked = max(e for e in ENDS if e < day)
        expected = QUARTERS[ENDS.index(asked)][3]
        assert set(held) == {expected}, day
    assert len(got) == 1257


# ---- the backtest and the trading run ------------------------------------------------

PARITY_START, PARITY_END = date(2023, 3, 1), date(2023, 5, 31)
EXECUTION = ExecutionSettings()


@pytest.fixture(scope="module")
def wavy(tmp_path_factory):
    """A market that crosses its 20-day average several times in a quarter."""
    days = [d for d in DAYS if d >= date(2022, 9, 1)]
    n = np.arange(len(days))
    closes = {
        "M.US": 100.0 * np.exp(0.06 * np.sin(n / 5.0)),
        "A.US": 50.0 * np.exp(0.001 * n + 0.02 * np.cos(n / 7.0)),
        "B.US": 80.0 * np.exp(-0.0005 * n + 0.03 * np.sin(n / 9.0)),
        "C.US": 20.0 * np.exp(0.0002 * n + 0.01 * np.sin(n / 4.0)),
    }
    db = _lake(tmp_path_factory.mktemp("wavy") / "lake.duckdb", closes, days)
    yield db
    db.close()


def _row(day, ticker, side, quantity, price) -> tuple:
    return (day, ticker, side, round(quantity, 6), round(price, 6))


def _backtest(strategy, lake, universe) -> list[tuple]:
    costs = CostModelSettings.realistic().build()
    broker = SimulatedBroker.from_execution(Portfolio(cash=10_000.0), EXECUTION, cost_model=costs)
    Backtester(
        strategies=[strategy],
        broker=broker,
        lake=lake,
        config=BacktestConfig(
            start=PARITY_START,
            end=PARITY_END,
            universe=universe,
            construction="single_winner",
            risk=RiskPolicy(),
        ),
    ).run()
    return [_row(f.filled_at.date(), f.ticker, f.side, f.quantity, f.price) for f in broker.fills]


def _trading_run(strategy, lake, universe, tmp_path) -> list[tuple]:
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    sid = registry.register(
        strategy, reports=[SurvivalReport(test_id="oos", passed=True, metrics={})]
    )
    seed_status(registry, sid, "active")
    settings = TickSettings(
        universe=universe,
        initial_cash=10_000.0,
        costs=CostModelSettings.realistic(),
        risk=RiskPolicy(),
        shadow_enabled=False,
        execution=EXECUTION,
        paper_fills="next_open",
        lots=LotSettings(),
    )
    for day in (d for d in DAYS if PARITY_START <= d <= PARITY_END):
        run_tick(state, lake, registry, settings, as_of=day, plan=TickPlan.default(settings))
    rows = state.sql(
        "SELECT f.filled_at, f.ticker, o.side, f.quantity, f.price FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id ORDER BY f.id"
    )
    state.close()
    return [
        _row(
            date.fromisoformat(r["filled_at"][:10]),
            r["ticker"],
            r["side"],
            r["quantity"],
            r["price"],
        )
        for r in rows
    ]


@pytest.mark.parametrize(
    ("make", "trades"),
    [
        (
            lambda: MarketSwitch(
                {
                    "watch": "M.US",
                    "days": 20,
                    "hold_when_yes": "A.US, B.US",
                    "hold_when_no": "C.US",
                    "how_much": "calmer",
                }
            ),
            9,
        ),
        (
            lambda: FixedMix(
                {"mix": "A.US 50%, B.US 30%", "rhythm": "monthly", "drift_limit": 0.02}
            ),
            4,
        ),
    ],
    ids=["market_switch", "fixed_mix"],
)
def test_the_backtest_and_the_trading_run_send_the_same_orders(make, trades, wavy, tmp_path):
    universe = ["M.US", "A.US", "B.US", "C.US"]
    expected = _backtest(make(), wavy, universe)
    assert len(expected) >= trades, "it must trade more than once"
    assert _trading_run(make(), wavy, universe, tmp_path) == expected

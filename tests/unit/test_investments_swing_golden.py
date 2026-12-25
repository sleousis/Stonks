"""Pin a whole ``investments_swing`` backtest on fixed synthetic data.

Guards speed work on the strategy and its context helpers: the fills, the
round-trip trades, the positions and the equity curve must stay the same.
The golden values in ``tests/fixtures/strategies/investments_swing_golden.json``
were produced by the code before the speed work (origin/main at eb0f2756).
Regenerate only for an intended change of behaviour:

    uv run python tests/unit/test_investments_swing_golden.py
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.lab.backtesting import run_backtest_with_fills
from stonks.lab.dataset import LabDataset
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.investments_swing import InvestmentsSwing

GOLDEN = Path(__file__).parent.parent / "fixtures" / "strategies" / "investments_swing_golden.json"
TICKERS = tuple(f"S{i:02d}.US" for i in range(18))
ETFS = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
SECTORS = ("Technology", "Healthcare", "Energy", "Industrials", "Utilities", "Financial Services")
DAYS = pd.bdate_range("2023-01-02", periods=800)
WINDOW = (date(2025, 3, 3), date(2025, 10, 31))
#: Loose enough for breakouts to pass on synthetic data, and for some bars
#: to trigger a breakout and a range breakout at once (the RS rank and the
#: regime of past days then pick one).
PARAMS: dict[str, Any] = {
    "min_rs_rank": 50.0,
    "vol_mult": 1.3,
    "max_last_contraction": 0.15,
    "require_rs_high": False,
    "min_rr": 1.5,
    # the golden pins the classic rules (design 3.2): the full playbook
    # rules are off and the old defaults hold
    "rule_preset": "classic",
}


def _path(rng: np.random.Generator, n: int, start: float) -> tuple[np.ndarray, np.ndarray]:
    """Closes and volumes in regimes: trends, contracting bases that break
    out on volume, sell-offs and noise."""
    logp, vols = np.empty(n), np.empty(n)
    i, prev, level = 0, "", math.log(start)
    while i < n:
        kind = str(rng.choice(["up", "base", "down", "noise"], p=[0.35, 0.3, 0.15, 0.2]))
        k = min(int(rng.integers(40, 70) if kind == "base" else rng.integers(15, 60)), n - i)
        vols[i : i + k] = 1e6 * np.exp(rng.normal(0.0, 0.3, k))
        if kind == "base":
            # swings around the level that shrink towards the breakout
            swing = np.abs(np.sin(np.arange(k) / 3.0)) * np.linspace(0.15, 0.01, k)
            logp[i : i + k] = level - swing + rng.normal(0.0, 0.002, k)
            vols[i : i + k] *= np.linspace(1.0, 0.5, k)
        else:
            mu, sigma = {"up": (0.003, 0.012), "down": (-0.006, 0.02), "noise": (0.0, 0.018)}[kind]
            steps = rng.normal(mu, sigma, k)
            if prev == "base" and kind == "up":  # the breakout bar out of the base
                steps[0] = 0.015
                vols[i] *= 4.0
            logp[i : i + k] = level + np.cumsum(steps)
        level = float(logp[i + k - 1])
        i, prev = i + k, kind
    spikes = rng.random(n) < 0.03
    vols[spikes] *= rng.uniform(1.6, 3.5, int(spikes.sum()))
    return np.exp(logp), vols


def _rows(rng: np.random.Generator, ticker: str, closes: np.ndarray, vols: np.ndarray, div: bool):
    spread = np.abs(rng.normal(0.0, 0.008, len(closes))) + 0.002
    opens = np.concatenate([[closes[0]], closes[:-1]]) * (1 + rng.normal(0.0, 0.003, len(closes)))
    highs = np.maximum(closes, opens) * (1 + spread)
    lows = np.minimum(closes, opens) * (1 - spread)
    # a dividend history: adj_close below close before each ex-date
    factor = np.ones(len(closes))
    if div:
        for ex in range(90, len(closes), 63):
            factor[:ex] *= 0.995
    return pd.DataFrame(
        {
            "ticker": ticker,
            "timestamp": DAYS,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "adj_close": closes * factor,
            "volume": np.round(vols),
        }
    )


def build_lake(path: Path) -> DuckDBLake:
    lake = DuckDBLake(path)
    lake.migrate()
    rng = np.random.default_rng(20261206)
    frames = []
    for i, t in enumerate(TICKERS):
        closes, vols = _path(rng, len(DAYS), 20.0 + 7 * i)
        frames.append(_rows(rng, t, closes, vols, div=i % 3 == 0))
    spy, spy_vol = _path(rng, len(DAYS), 400.0)
    frames.append(_rows(rng, "SPY.US", spy, spy_vol * 50, div=True))
    vix = 15.0 + 20.0 * np.abs(np.sin(np.arange(len(DAYS)) / 40.0)) + rng.normal(0, 1, len(DAYS))
    frames.append(_rows(rng, "VIX.INDX", vix, np.zeros(len(DAYS)), div=False))
    for e in ETFS:
        closes, vols = _path(rng, len(DAYS), 60.0)
        frames.append(_rows(rng, f"{e}.US", closes, vols, div=False))
    lake.upsert_bars(pd.concat(frames, ignore_index=True), Interval.DAY_1)
    lake.insert_missing_instruments(
        pd.DataFrame(
            {
                "id": list(TICKERS),
                "asset_class": "equity",
                "sector": [SECTORS[i % len(SECTORS)] for i in range(len(TICKERS))],
                # the playbook's universe gate needs the security type (R-1330-1);
                # the classic engine never reads it
                "security_type": "common_stock",
            }
        )
    )
    # S17 leaves the universe mid-window, S16 joins late
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {
                    "universe_id": "golden",
                    "ticker": t,
                    "start_date": date(2025, 6, 2) if t == "S16.US" else date(2020, 1, 1),
                    "end_date": date(2025, 7, 1) if t == "S17.US" else None,
                }
                for t in TICKERS
            ]
        )
    )
    reports = [
        {
            "ticker": t,
            "period_end": d - timedelta(days=30),
            "report_date": d,
            "before_after_market": "after",
            "currency": "USD",
            "eps_estimate": 1.0,
            "eps_actual": None,
            "eps_difference": None,
            "surprise_percent": None,
            "source": "t",
            "updated_at": datetime(2026, 1, 1),
        }
        for i, t in enumerate(TICKERS)
        for d in pd.date_range(
            date(2025, 1, 20) + timedelta(days=5 * i), periods=4, freq="91D"
        ).date.tolist()
    ]
    frame = pd.DataFrame(reports)
    lake.con.register("_e", frame)
    lake.con.execute("INSERT INTO earnings_calendar BY NAME SELECT * FROM _e")
    lake.con.unregister("_e")
    return lake


def _enc(x: Any) -> Any:
    if isinstance(x, float) and math.isnan(x):
        return "nan"
    if isinstance(x, datetime | date):
        return x.isoformat()
    return x


def compute_outputs(
    lake: DuckDBLake,
    params: dict[str, Any] | None = None,
    cls: type[InvestmentsSwing] = InvestmentsSwing,
) -> dict[str, Any]:
    dataset = LabDataset(
        lake=lake,
        universe=list(TICKERS),
        start=WINDOW[0],
        end=date(2026, 1, 23),
        universe_id="golden",
    )
    strategy = cls(dict(PARAMS if params is None else params))
    dataset = dataset.for_strategy(strategy)
    strategy.fit(dataset)
    report, fills = run_backtest_with_fills(strategy, dataset, WINDOW)
    positions: dict[str, float] = {}
    for f in fills:
        positions[f.ticker] = positions.get(f.ticker, 0.0) + f.signed_quantity
    trades = getattr(report, "trades", None) or ()
    return {
        "fills": [
            [f.order_client_id, f.ticker, f.side, f.quantity, f.price, f.fee, _enc(f.filled_at)]
            for f in fills
        ],
        "trades": [
            {k: _enc(v) for k, v in sorted(vars(t).items()) if isinstance(v, int | float | str)}
            for t in trades
        ],
        "positions": {t: q for t, q in sorted(positions.items()) if q != 0},
        "equity": [
            [_enc(d), v] for d, v in zip(report.equity_dates, report.equity_curve, strict=True)
        ],
    }


@pytest.fixture(scope="module")
def golden_lake(tmp_path_factory):
    lake = build_lake(tmp_path_factory.mktemp("swing_golden") / "lake.duckdb")
    yield lake
    lake.close()


def test_backtest_matches_the_golden_run(golden_lake):
    golden = json.loads(GOLDEN.read_text())
    actual = json.loads(json.dumps(compute_outputs(golden_lake)))
    assert actual.keys() == golden.keys()
    for name in golden:
        assert _close(actual[name], golden[name]), name


V1 = Path(__file__).parent.parent / "fixtures" / "strategies" / "investments_swing_params_v1.json"


def test_a_stored_v1_parameter_set_reproduces_the_golden_run(golden_lake):
    """Design 3.3: a complete pre-extension set (no ``rule_preset``) loads
    as classic and reproduces the classic golden."""
    params = {
        **json.loads(V1.read_text()),
        **{k: v for k, v in PARAMS.items() if k != "rule_preset"},
    }
    golden = json.loads(GOLDEN.read_text())
    actual = json.loads(json.dumps(compute_outputs(golden_lake, params)))
    for name in golden:
        assert _close(actual[name], golden[name]), name


def test_golden_run_is_not_trivial():
    """The golden run must trade every branch, not sit in cash."""
    golden = json.loads(GOLDEN.read_text())
    assert len(golden["fills"]) >= 20
    branches = {f[1] for f in golden["fills"]}
    assert len(branches) >= 5
    assert len({round(v, 6) for _, v in golden["equity"]}) > 50


def _close(a: Any, b: Any) -> bool:
    """Structural equality with a tiny float tolerance: the last bits of
    floating-point results differ across OSes and Python builds."""
    if isinstance(a, float) or isinstance(b, float):
        return (
            isinstance(a, int | float)
            and isinstance(b, int | float)
            and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
        )
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    return a == b


if __name__ == "__main__":
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        lake = build_lake(Path(tmp) / "lake.duckdb")
        try:
            outputs = compute_outputs(lake)
        finally:
            lake.close()
    GOLDEN.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN.write_text(json.dumps(outputs, indent=1, sort_keys=True) + "\n")
    print(f"wrote {GOLDEN}: {len(outputs['fills'])} fills")  # noqa: T201

"""Perturbation test: run a baseline backtest, then repeat against copies of
the universe's bars with multiplicative gaussian noise and check how
correlated the equity curves' per-bar returns stay.

The gate is the correlation of per-bar returns (RS-10), not of equity
levels: any two rising curves correlate above 0.8 in level even when the
noisy run makes entirely different trades. The level correlation is still
reported as ``level_correlation_min``. A pair of runs with no return
variance (neither trades) correlates at 0 and fails.

Like the MCPT, each noise level reads the bars of the run's own interval up
to the window end (full history, so strategy look-backs still have data),
with coarser intervals rebuilt from them, on a scratch lake that holds an
unmodified copy of every other table a strategy may read (instruments,
statements, dividends, macro series, ...; see ``lab.scratch_lake``).
Because the noise is baked into the table once, every read path sees it:
``get_bars``, ``get_prices`` and the engine's own SQL all read the same
perturbed bars, and the same bar always reads back the same perturbed
price. Finer bars the lake also holds are not read, so storing them changes
no result.

Noise model: one standard-normal draw ``z`` per bar, from a stream of its
own per ticker (``seed`` and the ticker), shared across noise levels; at
level ``sigma`` the bar's ``open/high/low/close/adj_close`` are all scaled
by ``exp(sigma * z)``, so OHLC ordering is preserved and prices stay
positive. Volume is left untouched.

Window (BL-21): the baseline and every noisy run backtest the validation
window (``window="val"``, the default: the embargoed window the tuner
never saw, see ``lab.dataset.scoring_window``); ``window="full"`` scores
the whole dataset as before. Noise covers every bar up to the window end,
look-back history included.

Noise levels run as ``lab.parallel.run_tasks`` tasks on ``max_workers``
processes (default ``lab.parallel.default_max_workers()``; 1 runs them
in-process). The noise draws are made once in this process, so the report is
identical for any worker count provided the strategy's ``save``/``load``
round-trip is exact.
"""

from __future__ import annotations

import dataclasses
import math
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.protocols import Strategy, SurvivalReport
from stonks.lab.backtesting import run_backtest
from stonks.lab.dataset import LabDataset, ScoringWindow, data_tickers, scoring_window
from stonks.lab.lake_copy import unread_tables
from stonks.lab.parallel import PortableLake, PortableStrategy, run_tasks
from stonks.lab.survival.permutation import _coarser_intervals, _history_bars
from stonks.logging import get_logger

_log = get_logger("stonks.lab.survival.perturbation")

_PRICE_COLS = ("open", "high", "low", "close", "adj_close")


class PerturbationTest:
    id = "perturbation"
    #: Share of the suite's progress bar (heavy: it re-runs the strategy).
    progress_weight = 2

    #: Plain words for each option, shown by the console's options editor.
    option_help: ClassVar[dict[str, str]] = {
        "noise_sigmas": "Noise levels added to prices, as fractions.",
        "min_correlation": "Lowest correlation of daily returns with the clean run that passes.",
        "window": "Which data to test on: val is the held-out window, full is all of it.",
    }

    def __init__(
        self,
        noise_sigmas: Sequence[float] = (0.0, 0.005, 0.01),
        min_correlation: float = 0.8,
        seed: int = 0,
        window: ScoringWindow = "val",
        max_workers: int | None = None,
    ) -> None:
        if window not in ("val", "full"):
            raise ValueError(f"window must be 'val' or 'full', got {window!r}")
        if max_workers is not None and max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        self._sigmas = list(noise_sigmas)
        self._min_corr = min_correlation
        self._seed = seed
        self._window: ScoringWindow = window
        self._max_workers = max_workers

    def run(self, strategy: Strategy, context: LabDataset) -> SurvivalReport:
        window = scoring_window(context, strategy, self._window)
        _log.info(
            "perturbation.start",
            seed=self._seed,
            sigmas=self._sigmas,
            window=[str(w) for w in window],
        )
        baseline = list(run_backtest(strategy, context, window).equity_curve)

        interval = getattr(context, "interval", Interval.DAY_1)
        history = _history_bars(context, interval, window, adjusted=False)
        frames = {t: bars for t, (bars, _) in history.items()}
        noisy = [s for s in self._sigmas if s != 0.0]
        source = PortableLake(
            context.lake, data_tickers(context), leave_out=unread_tables(strategy)
        )
        try:
            curves = run_tasks(
                _noisy_curve,
                noisy,
                payload=_NoiseRun(
                    context=dataclasses.replace(context, lake=None),
                    source=source,
                    strategy=PortableStrategy(strategy),
                    frames=frames,
                    noise={t: _draws(self._seed, t, len(bars)) for t, bars in frames.items()},
                    interval=interval,
                    coarser=_coarser_intervals(context, interval),
                    window=window,
                ),
                max_workers=self._max_workers,
                label="Noise levels",
                unit="noise level",
            )
        finally:
            source.close()  # the scratch lake of in-process runs
        by_sigma = dict(zip(noisy, curves, strict=True))
        base_returns = _returns(baseline)
        correlations = [
            1.0 if sigma == 0.0 else _pearson(base_returns, _returns(by_sigma[sigma]))
            for sigma in self._sigmas
        ]
        levels = [
            1.0 if sigma == 0.0 else _pearson(baseline, by_sigma[sigma]) for sigma in self._sigmas
        ]

        mean_corr = sum(correlations) / len(correlations) if correlations else 0.0
        min_corr = min(correlations) if correlations else 0.0
        metrics = {
            "correlation_mean": mean_corr,
            "correlation_min": min_corr,
            "level_correlation_min": min(levels) if levels else 0.0,
            "levels_tested": float(len(self._sigmas)),
        }
        passed = min_corr >= self._min_corr
        return SurvivalReport(
            test_id=self.id,
            passed=passed,
            metrics=metrics,
            notes=f"seed={self._seed}; window={self._window}",
        )


@dataclass
class _NoiseRun:
    """Per-worker state of the noisy runs: the dataset (lake detached),
    its universe tables, the strategy, the real bars and the noise draws."""

    context: Any
    source: PortableLake
    strategy: PortableStrategy
    frames: Mapping[str, pd.DataFrame]
    noise: Mapping[str, np.ndarray]
    interval: Interval
    coarser: Sequence[Interval]
    window: tuple[date, date]


def _noisy_curve(run: _NoiseRun, sigma: float) -> list[float]:
    frames = {t: _with_noise(bars, run.noise[t], sigma) for t, bars in run.frames.items()}
    with run.source.scratch(raw=True).sample(frames, run.interval, run.coarser) as lake:
        dataset = dataclasses.replace(run.context, lake=lake)
        report = run_backtest(run.strategy.strategy, dataset, run.window, lake=lake)
    return list(report.equity_curve)


def _draws(seed: int, ticker: str, n: int) -> np.ndarray:
    """One draw per bar of ``ticker``, whatever else is in the universe."""
    return np.random.default_rng([seed, zlib.crc32(ticker.encode())]).standard_normal(n)


def _with_noise(bars: pd.DataFrame, z: np.ndarray, sigma: float) -> pd.DataFrame:
    noisy = bars.copy()
    factor = np.exp(sigma * z)
    for col in _PRICE_COLS:
        noisy[col] = noisy[col].astype(float) * factor
    return noisy


def _returns(curve: Sequence[float]) -> list[float]:
    """Per-bar simple returns of an equity curve (0 where the prior mark is
    not positive)."""
    return [(b / a - 1.0) if a > 0 else 0.0 for a, b in zip(curve[:-1], curve[1:], strict=True)]


def _pearson(a: Sequence[float], b: Sequence[float]) -> float:
    n = min(len(a), len(b))
    if n < 2:
        return 0.0
    a, b = list(a[:n]), list(b[:n])
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((a[i] - ma) * (b[i] - mb) for i in range(n))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    denom = math.sqrt(va * vb)
    return num / denom if denom > 0 else 0.0

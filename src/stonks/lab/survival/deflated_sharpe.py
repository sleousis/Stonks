"""Deflated Sharpe survival test (BL-14; Bailey & Lopez de Prado 2014).

The best of many noisy trials is biased upward (principle P3). The test
asks how likely the selected strategy's **validation** Sharpe is to beat
the Sharpe the best of the tried configurations would show with no skill:

- ``N`` is the cumulative trial count of the strategy class
  (``include_prior_runs``, since repeated lab runs are trials too) or this
  run's count; ``N_eff`` scales it by how independent the trials are,
  measured on the trial-return correlation (``n_eff_method``).
- ``V`` is the cross-trial variance of the per-bar trial Sharpes.
- ``SR0 = expected_max_sharpe(N_eff, V)`` and
  ``DSR = psr(SR, SR0, T, skew, kurt, rho)`` on the validation returns.

It passes at ``DSR >= min_dsr``. The trials come from the run through the
``bind_run(ctx)`` hook (``ctx.trial_matrix``, else the ledger's saved
matrix); with no trial returns to deflate by, the test fails with an
"insufficient data" note rather than passing. With ``N = 1`` the DSR is
``PSR(0)``.

A strategy with one setting has no trials to compare: its luck comes from
how often its maker looked (REQ-FLOW-HONEST-4). ``N`` is then every distinct
look and trial of its lineage, and ``V`` the spread of the Sharpes those
looks showed. Below :data:`MIN_SERIES` distinct return series that spread
means little, so ``V`` is the spread pure noise has over the same bars,
``1 / T``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from stonks.core.protocols import Strategy, SurvivalReport
from stonks.lab.backtesting import run_backtest
from stonks.lab.trials import LabRunContext, LookSeries, TrialMatrix
from stonks.stats.sharpe import (
    NEffMethod,
    ReturnMoments,
    deflated_sharpe_inputs,
    expected_max_sharpe,
    psr,
    return_moments,
    sharpe_variance,
)

__all__ = [
    "MIN_SERIES",
    "ONE_SETTING_NOTE",
    "DeflatedSharpeTest",
    "bound_trial_matrix",
    "look_variance",
    "usable_trial_columns",
]

#: What a test that judges a search says of a strategy with one setting.
ONE_SETTING_NOTE = "Not needed: one setting"
#: Fewest distinct return series whose spread says anything.
MIN_SERIES = 8
#: Two series this alike showed the same strategy.
_SAME_SERIES_CORR = 0.999
#: The most series compared, the latest first.
_MAX_SERIES = 200
#: Fewest validation returns the moments (skew, kurtosis, rho) need.
MIN_BARS = 3
_RHO_CLIP = 0.95


class DeflatedSharpeTest:
    id = "deflated_sharpe"

    class Options(BaseModel):
        model_config = ConfigDict(extra="forbid")

        min_dsr: float = Field(
            0.95,
            ge=0.8,
            le=0.99,
            description="Lowest deflated Sharpe probability that passes. It discounts luck from trying many settings.",
        )
        include_prior_runs: bool = Field(
            default=True,
            description="Count the settings tried in earlier lab runs of this strategy too.",
        )
        n_eff_method: NEffMethod = Field(
            default="effective_rank",
            description="How to count trials that behave alike as fewer independent ones.",
        )

    def __init__(
        self,
        min_dsr: float = 0.95,
        include_prior_runs: bool = True,
        n_eff_method: NEffMethod = "effective_rank",
    ) -> None:
        self.min_dsr = min_dsr
        self.include_prior_runs = include_prior_runs
        self.n_eff_method: NEffMethod = n_eff_method
        self._ctx: LabRunContext | None = None

    def bind_run(self, ctx: LabRunContext) -> None:
        self._ctx = ctx

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        report = run_backtest(strategy, context, context.val_window)
        return self.evaluate(
            np.asarray(report.returns, dtype=float), per_year=float(report.periods_per_year)
        )

    def evaluate(self, val_returns: np.ndarray, *, per_year: float = 252.0) -> SurvivalReport:
        """Judge the selected strategy's per-bar validation returns, of which
        ``per_year`` make a year."""
        nan = float("nan")
        mom = return_moments(val_returns)
        rho = float(np.clip(mom.rho, -_RHO_CLIP, _RHO_CLIP))
        metrics: dict[str, float] = {
            "n_trials": 0.0,
            "n_trials_run": 0.0,
            "n_trials_usable": 0.0,
            "n_eff": nan,
            "var_sr": nan,
            "sr0_per_bar": nan,
            "sr_per_bar": mom.sharpe,
            "sharpe_se": nan,
            "skew": mom.skew,
            "kurtosis": mom.kurt,
            "rho": mom.rho,
            "n_bars": float(mom.n),
            "psr0": nan,
            "dsr": nan,
        }
        if mom.n >= MIN_BARS:
            var = sharpe_variance(mom.sharpe, mom.n, mom.skew, mom.kurt, rho)
            metrics["sharpe_se"] = math.sqrt(var) if var > 0 else nan
            metrics["psr0"] = psr(mom.sharpe, 0.0, mom.n, mom.skew, mom.kurt, rho)

        ctx = self._ctx
        if ctx is None:
            return self._fail(metrics, "no trial data (bind_run was not called)")
        n_trials = self.trial_count(ctx)
        metrics["n_trials"] = float(n_trials)
        metrics["n_trials_run"] = float(ctx.n_trials_run)
        if n_trials < 1:
            return self._fail(metrics, "the run recorded no trials")
        if ctx.one_setting:
            return self._evaluate_one(ctx, val_returns, mom, rho, n_trials, per_year, metrics)
        matrix = bound_trial_matrix(ctx)
        if matrix is None:
            return self._fail(metrics, "the tuner reported no per-bar trial returns")
        usable = usable_trial_columns(matrix.values)
        metrics["n_trials_usable"] = float(len(usable))
        if not usable:
            return self._fail(metrics, "every trial failed or was flat")
        if len(usable) < 2 and n_trials > 1:
            # One column can't measure the trials' dispersion (V), so SR0
            # would collapse to 0 and skip the deflation entirely.
            return self._fail(
                metrics, f"only {len(usable)} usable trial return series for {n_trials} trials"
            )
        if mom.n < MIN_BARS:
            return self._fail(metrics, f"{mom.n} validation returns < {MIN_BARS}")

        inputs = deflated_sharpe_inputs(
            matrix.values[:, usable], self.n_eff_method, n_trials=n_trials
        )
        dsr = psr(mom.sharpe, inputs.sr0, mom.n, mom.skew, mom.kurt, rho)
        metrics.update(n_eff=inputs.n_eff, var_sr=inputs.var_sr, sr0_per_bar=inputs.sr0, dsr=dsr)
        return self._judged(metrics, dsr)

    def _evaluate_one(
        self,
        ctx: LabRunContext,
        val_returns: np.ndarray,
        mom: ReturnMoments,
        rho: float,
        n_trials: int,
        per_year: float,
        metrics: dict[str, float],
    ) -> SurvivalReport:
        """One setting: the luck of looking often, not of searching."""
        finite = np.asarray(val_returns, dtype=float)
        finite = finite[np.isfinite(finite)]
        if mom.n < MIN_BARS:
            return self._fail(metrics, f"{mom.n} validation returns < {MIN_BARS}")
        if float(finite.std()) == 0:
            return self._fail(metrics, "the strategy never moved in the validation window")
        metrics["n_trials_usable"] = 1.0
        series = ctx.lineage.series if ctx.lineage is not None else ()
        var, distinct = look_variance(
            [LookSeries(finite, per_year), *series], n_bars=mom.n, per_year=per_year
        )
        sr0 = expected_max_sharpe(n_trials, var)
        dsr = psr(mom.sharpe, sr0, mom.n, mom.skew, mom.kurt, rho)
        metrics.update(
            n_eff=float(n_trials),
            var_sr=var,
            sr0_per_bar=sr0,
            dsr=dsr,
            n_series=float(distinct),
        )
        return self._judged(metrics, dsr)

    def _judged(self, metrics: dict[str, float], dsr: float) -> SurvivalReport:
        passed = dsr >= self.min_dsr
        notes = "" if passed else f"DSR {dsr:.3f} < {self.min_dsr}"
        return SurvivalReport(test_id=self.id, passed=passed, metrics=metrics, notes=notes)

    def trial_count(self, ctx: LabRunContext) -> int:
        """The trials this run is judged against: with prior runs, every
        trial of the class or the research family, each once (roadmap 22.9,
        P2), else only this run's.

        With a lineage, what its maker already looked at always counts: it
        is the same person trying the same idea again (REQ-FLOW-HONEST-4).
        The class count says nothing about one rule among many, so a
        strategy with one setting is judged by its lineage and family."""
        if ctx.lineage is not None:
            own = ctx.lineage.n_before + max(1, ctx.n_trials_run)
            if ctx.one_setting:
                return max(own, ctx.n_trials_family)
            if not self.include_prior_runs:
                return own
            return max(own, ctx.n_trials_class, ctx.n_trials_family, ctx.n_trials_searched)
        if not self.include_prior_runs:
            return ctx.n_trials_run
        return max(ctx.n_trials_class, ctx.n_trials_family, ctx.n_trials_searched)

    def _fail(self, metrics: dict[str, float], reason: str) -> SurvivalReport:
        return SurvivalReport(
            test_id=self.id, passed=False, metrics=metrics, notes=f"insufficient data: {reason}"
        )


def bound_trial_matrix(ctx: LabRunContext) -> TrialMatrix | None:
    """The run's per-bar trial returns: ``ctx.trial_matrix``, else the one
    the ledger saved for ``ctx.run_id``; ``None`` when neither exists."""
    if ctx.trial_matrix is not None:
        return ctx.trial_matrix
    if ctx.ledger is not None:
        return ctx.ledger.trial_matrix(ctx.run_id)
    return None


def look_variance(
    series: Sequence[LookSeries], *, n_bars: int, per_year: float
) -> tuple[float, int]:
    """``(variance of the per-bar Sharpes, distinct series)`` of what was
    shown: the spread of the distinct series' Sharpes, or the ``1 / n_bars``
    of pure noise below :data:`MIN_SERIES` of them. Sharpes are compared per
    year, since looks may use other bar sizes, and brought back to bars of
    which ``per_year`` make a year."""
    kept: list[tuple[np.ndarray, float]] = []
    yearly: list[float] = []
    for item in series[:_MAX_SERIES]:
        values = np.asarray(item.returns, dtype=float)
        values = values[np.isfinite(values)]
        if values.size < MIN_BARS or float(values.std()) == 0 or item.per_year <= 0:
            continue
        if any(_same_series(values, other) for other, _ in kept):
            continue
        kept.append((values, item.per_year))
        yearly.append(return_moments(values).sharpe * math.sqrt(item.per_year))
    if len(kept) < MIN_SERIES:
        return 1.0 / n_bars, len(kept)
    return float(np.var(yearly, ddof=1)) / per_year, len(kept)


def _same_series(a: np.ndarray, b: np.ndarray) -> bool:
    if a.size != b.size:
        return False
    return float(np.corrcoef(a, b)[0, 1]) >= _SAME_SERIES_CORR


def usable_trial_columns(values: np.ndarray) -> list[int]:
    """Indices of trial columns with at least 3 finite, non-constant bars
    (failed and flat trials carry no Sharpe to compare)."""
    out = []
    for j in range(values.shape[1]):
        col = values[:, j]
        finite = col[np.isfinite(col)]
        if finite.size > 2 and float(finite.std()) > 0:
            out.append(j)
    return out

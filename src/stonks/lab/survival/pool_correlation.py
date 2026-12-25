"""Correlation-to-pool survival test (BL-47, principle P17; Tulchinsky,
Meucci): a new strategy must bring something the active pool lacks.

It backtests the candidate and every active strategy on the validation
window (or the full window) and correlates their daily returns. It fails
when the correlation with any pool member is above ``max_correlation``
(0.7), unless the candidate's IR (the annualised Sharpe of its returns) is
at least ``ir_margin`` (10%) better than that member's. A pool member with
the candidate's own class and params is the candidate itself and is left
out.

The pool is the registry's active list: the ``registry`` handed to the
constructor or to :meth:`PoolCorrelationTest.bind_registry` (the lab binds
its own), else the one ``load_settings()`` points at. The test is in the
``promotion`` preset (REQ-STRAT-GATE-15). Each member is
backtested on its own universe (the one its lab run recorded in the
artifact's manifest), else the candidate's. An empty pool passes: there is
nothing to be redundant with. A member that fails to load or backtest, or
that has too few paired returns, is skipped and named in the notes; when
the pool is not empty but no member could be compared, the test fails with
"insufficient data" (P17 fails closed, BE-26). Pool backtests run one
after another (the pool is a handful of strategies).
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.core.protocols import Strategy, SurvivalReport
from stonks.lab.backtesting import run_backtest
from stonks.logging import get_logger

_log = get_logger("stonks.lab.survival.pool_correlation")

#: ``(id, strategy)`` or ``(id, strategy, universe)``; without a universe
#: the member is backtested on the candidate's.
Member = tuple[str, Strategy] | tuple[str, Strategy, Sequence[str] | None]


def _returns(report: Any) -> pd.Series:
    curve = pd.Series(list(report.equity_curve), index=list(report.equity_dates), dtype=float)
    return curve.pct_change(fill_method=None).iloc[1:]


def _ir(returns: pd.Series) -> float:
    values = returns.to_numpy(dtype=float)
    sd = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
    if not sd > 0 or not math.isfinite(sd):
        return 0.0
    return float(np.mean(values)) / sd * math.sqrt(252)


def _same(a: Any, b: Any) -> bool:
    return type(a) is type(b) and getattr(a, "params", None) == getattr(b, "params", None)


def _configured_pool() -> list[Member]:
    """The active strategies of the configured install (none without one)."""
    from pathlib import Path

    from stonks.config import load_settings
    from stonks.registry.store import StrategyRegistry
    from stonks.store.state import SqliteState

    settings = load_settings()
    if not Path(settings.state.path).exists():
        return []
    with SqliteState(settings.state.path) as state:
        return _registry_pool(
            StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        )


def _registry_pool(registry: Any) -> list[Member]:
    """Every active strategy with the universe its lab run recorded. One
    that fails to load stays in the pool as ``None``, so it counts as a
    member that could not be compared."""
    out: list[Member] = []
    for handle in registry.list_active():
        try:
            out.append((handle.id, registry.load(handle.id), _recorded_universe(registry, handle)))
        except Exception as exc:
            _log.warning("pool_correlation.load_failed", strategy_id=handle.id, error=str(exc))
            out.append((handle.id, None, None))  # type: ignore[arg-type]
    return out


def _recorded_universe(registry: Any, handle: Any) -> list[str] | None:
    """The universe in the artifact's lab manifest, ``None`` when absent."""
    from stonks.registry.artifact import ArtifactBundle

    try:
        path = registry.resolve_artifact_path(str(handle.artifact_path))
        dataset = ArtifactBundle.load(path).meta.get("manifest", {}).get("dataset", {})
    except Exception:  # no bundle or no manifest: use the candidate's universe
        return None
    universe = dataset.get("universe") if isinstance(dataset, dict) else None
    return [str(t) for t in universe] if universe else None


def _member_context(context: Any, universe: Sequence[str] | None) -> Any:
    """``context`` over the member's own universe, when it has one."""
    if not universe or list(universe) == list(context.universe):
        return context
    return dataclasses.replace(context, universe=list(universe), universe_id=None)


class PoolCorrelationTest:
    id = "pool_correlation"

    class Options(BaseModel):
        model_config = ConfigDict(extra="forbid")

        max_correlation: float = Field(
            0.7,
            gt=0.0,
            le=1.0,
            description="Highest return correlation allowed with any active strategy.",
        )
        #: A correlated candidate passes when its IR beats the member's by this share.
        ir_margin: float = Field(
            0.1,
            ge=0.0,
            description="A correlated strategy still passes when its Sharpe is this share better.",
        )
        window: Literal["val", "full"] = Field(
            "val", description="Compare returns on the held-out window or on the whole window."
        )
        #: Fewest paired daily returns a correlation needs.
        min_bars: int = Field(
            20, ge=3, description="Fewest shared daily returns needed to measure a correlation."
        )

    @classmethod
    def build(cls, options: PoolCorrelationTest.Options) -> PoolCorrelationTest:
        return cls(**options.model_dump())

    def __init__(
        self,
        max_correlation: float = 0.7,
        ir_margin: float = 0.1,
        window: Literal["val", "full"] = "val",
        min_bars: int = 20,
        *,
        pool: Sequence[Member] | None = None,
        registry: Any = None,
    ) -> None:
        self.max_correlation = float(max_correlation)
        self.ir_margin = float(ir_margin)
        self.window = window
        self.min_bars = int(min_bars)
        self._pool = None if pool is None else list(pool)
        self._registry = registry

    def bind_registry(self, registry: Any) -> None:
        """Use ``registry``'s active list as the pool, unless a pool or a
        registry was given up front. The lab calls this with the registry
        of its own state (the test is in the ``promotion`` preset,
        REQ-STRAT-GATE-15). The pool is read now, so the run never touches
        that state again, whichever thread it runs on."""
        if self._pool is None and self._registry is None:
            self._pool = _registry_pool(registry)

    def _members(self) -> list[Member]:
        if self._pool is not None:
            return self._pool
        if self._registry is not None:
            return _registry_pool(self._registry)
        return _configured_pool()

    def _beats(self, candidate_ir: float, member_ir: float) -> bool:
        return candidate_ir >= member_ir + self.ir_margin * abs(member_ir)

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        window = context.val_window if self.window == "val" else context.full_window
        members = [
            (m[0], m[1], m[2] if len(m) > 2 else None)  # type: ignore[misc]
            for m in self._members()
            if not _same(m[1], strategy)
        ]
        candidate = _returns(run_backtest(strategy, context, window, benchmark=None))
        candidate_ir = _ir(candidate)
        metrics: dict[str, float] = {
            "candidate_ir": candidate_ir,
            "pool_size": float(len(members)),
            "max_correlation": 0.0,
        }
        if not members:
            return SurvivalReport(
                test_id=self.id,
                passed=True,
                metrics=metrics,
                notes="no active strategies to compare with",
            )
        blockers: list[str] = []
        skipped: list[str] = []
        compared = 0
        worst = -math.inf
        for sid, member, universe in members:
            if member is None:  # failed to load
                skipped.append(sid)
                continue
            try:
                ctx = _member_context(context, universe)
                theirs = _returns(run_backtest(member, ctx, window, benchmark=None))
            except Exception as exc:
                _log.warning("pool_correlation.backtest_failed", strategy_id=sid, error=str(exc))
                skipped.append(sid)
                continue
            paired = pd.concat([candidate, theirs], axis=1, join="inner").dropna()
            member_ir = _ir(theirs)
            metrics[f"member_ir:{sid}"] = member_ir
            if len(paired) < self.min_bars or paired.std(ddof=1).min() <= 0:
                skipped.append(sid)
                continue
            corr = float(np.corrcoef(paired.iloc[:, 0], paired.iloc[:, 1])[0, 1])
            compared += 1
            metrics[f"correlation:{sid}"] = corr
            worst = max(worst, corr)
            if corr > self.max_correlation and not self._beats(candidate_ir, member_ir):
                blockers.append(f"{sid} (corr {corr:.2f}, IR {member_ir:.2f})")
        metrics["max_correlation"] = worst if math.isfinite(worst) else 0.0
        notes = (
            f"candidate IR {candidate_ir:.2f}, max correlation {metrics['max_correlation']:.2f}"
            f" (limit {self.max_correlation:g}, unless IR is {self.ir_margin:.0%} better)"
        )
        if blockers:
            notes += "; too close to " + ", ".join(blockers)
        if skipped:
            notes += "; skipped " + ", ".join(skipped)
        metrics["pool_compared"] = float(compared)
        if compared == 0:
            return SurvivalReport(
                test_id=self.id,
                passed=False,
                metrics=metrics,
                notes=f"insufficient data: no pool member could be compared; {notes}",
            )
        return SurvivalReport(test_id=self.id, passed=not blockers, metrics=metrics, notes=notes)

"""The factor bench (roadmap 23.13): score every factor on one universe and
window, and say which still work.

For each factor the bench computes the IC at one horizon on sampled dates
(the tear sheet's convention: forward returns from the next open, read only
inside the window, P12), its Newey-West t-stat and a two-sided p-value. The
p-values of all factors go through Benjamini-Hochberg at ``q`` (P2, many
tests at once), and each factor gets a label:

- ``alive``: significant after FDR, with the sign its hypothesis predicts;
- ``reversed``: significant after FDR, with the opposite sign;
- ``dead``: not significant after FDR;
- ``n/a``: no IC at all (no values, too few names).

For a published factor the bench also reports the IC after publication, so
decay is visible next to the verdict.

Every factor benched is one trial in the trial ledger (:mod:`stonks.lab.trials`),
all in the research family ``factor_bench``, so the count of factors ever
looked at survives across runs and later tests can deflate for it.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal

import pandas as pd

from stonks.core.json_safe import json_safe
from stonks.factors.base import Factor
from stonks.factors.engine import PanelRequest
from stonks.factors.panels import FactorEngine
from stonks.factors.tearsheet import (
    TearSheetOptions,
    data_evidence,
    forward_panels,
    period_ics,
)
from stonks.features.forward_returns import NoSharedTimeError
from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.logging import get_logger
from stonks.stats.cross_section import MIN_UNIVERSE, horizon_ic, overlap_lags
from stonks.stats.multiple_testing import benjamini_hochberg

__all__ = ["BENCH_FAMILY", "BenchResult", "BenchRow", "factor_bench", "record_bench"]

_log = get_logger("stonks.factors.bench")

#: The trial-ledger family every bench run belongs to.
BENCH_FAMILY = "factor_bench"
BENCH_CLASS = "stonks.factors.bench:FactorBench"

Label = Literal["alive", "reversed", "dead", "n/a"]


@dataclass(frozen=True)
class BenchRow:
    factor_id: str
    family: str
    direction: int
    n_dates: int
    mean_ic: float
    t_stat_hac: float
    #: Two-sided, from the HAC t-stat on a normal.
    p_value: float
    label: Label
    #: Mean IC after publication, for a factor with a source paper.
    post_publication_ic: float | None = None
    #: Years in which delisted names had a value more than 10 points less
    #: often than active ones (REQ-LEAD-HIST-3).
    delisted_gap_years: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class BenchResult:
    window: tuple[str, str]
    interval: str
    universe_id: str | None
    n_tickers: int
    horizon: int
    every_bars: int
    #: The false discovery rate.
    q: float
    rows: list[BenchRow] = field(default_factory=list)
    status: str = "ok"
    note: str = ""
    #: The trial-ledger run, once recorded.
    run_id: str | None = None
    #: Factors benched in every run so far, this one included.
    n_trials_family: int = 0
    #: How point in time the statements and estimates the factors read are,
    #: per year (REQ-LEAD-HIST-2 and -4, ``EvidenceReport.to_dict``).
    evidence: dict[str, Any] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        out = {"alive": 0, "reversed": 0, "dead": 0, "n/a": 0}
        for row in self.rows:
            out[row.label] += 1
        return out

    def to_dict(self) -> dict[str, Any]:
        return json_safe(asdict(self) | {"counts": self.counts()})


def two_sided_p(t_stat: float) -> float:
    """The two-sided p-value of ``t_stat`` on a standard normal; NaN stays NaN."""
    if math.isnan(t_stat):
        return math.nan
    return math.erfc(abs(t_stat) / math.sqrt(2.0))


def label_rows(
    stats: Sequence[tuple[Factor, int, float, float, float | None]], q: float
) -> list[BenchRow]:
    """Label ``(factor, n_dates, mean_ic, t_stat, post_publication_ic)`` rows
    with Benjamini-Hochberg over the factors that have a p-value."""
    p = [two_sided_p(t) for _, _, _, t, _ in stats]
    tested = [i for i, v in enumerate(p) if math.isfinite(v)]
    reject = benjamini_hochberg([p[i] for i in tested], q=q)
    significant = {i for i, r in zip(tested, reject, strict=True) if r}
    rows = []
    for i, (factor, n, ic, t, post) in enumerate(stats):
        label: Label
        if i not in tested:
            label = "n/a"
        elif i in significant:
            label = "alive" if ic * factor.direction > 0 else "reversed"
        else:
            label = "dead"
        rows.append(
            BenchRow(
                factor_id=factor.id,
                family=factor.family,
                direction=factor.direction,
                n_dates=n,
                mean_ic=ic,
                t_stat_hac=t,
                p_value=p[i],
                label=label,
                post_publication_ic=post,
            )
        )
    return rows


def factor_bench(
    factors: Sequence[Factor],
    lake: Any,
    request: PanelRequest,
    *,
    horizon: int = 21,
    every_bars: int = 5,
    q: float = 0.1,
    min_names: int = 5,
    engine: FactorEngine | None = None,
) -> BenchResult:
    """Score ``factors`` over ``request`` and label each (module doc)."""
    if not 0 < q < 1:
        raise ValueError("q must be between 0 and 1")
    opts = TearSheetOptions(horizons=(horizon,), every_bars=every_bars, min_names=min_names)
    base: dict[str, Any] = {
        "window": (request.start.isoformat(), request.end.isoformat()),
        "interval": request.interval.code,
        "universe_id": request.universe_id,
        "n_tickers": len(request.universe),
        "horizon": horizon,
        "every_bars": every_bars,
        "q": q,
    }
    if len(request.universe) < MIN_UNIVERSE:
        note = f"needs at least {MIN_UNIVERSE} tickers, got {len(request.universe)}"
        return BenchResult(**base, status="n/a", note=note)
    engine = engine or FactorEngine(lake)
    try:
        forward = forward_panels(lake, request, (horizon,), every_bars)
    except NoSharedTimeError as exc:
        return BenchResult(**base, status="n/a", note=str(exc))
    sampled = forward.dates
    if sampled.empty:
        return BenchResult(**base, status="n/a", note="no bars in the window")
    fwd = forward.by_horizon[horizon]
    lags = overlap_lags(horizon, every_bars)
    stats: list[tuple[Factor, int, float, float, float | None]] = []
    gaps: dict[str, list[int]] = {}
    panels = engine.panels(factors, request, dates=sampled)
    for factor, panel in zip(factors, panels, strict=True):
        scores = panel.reindex(index=sampled, columns=list(request.universe))
        _, by_year = data_evidence(
            factor, lake, request, scores, sectors=False, report=False, present=fwd.notna()
        )
        gaps[factor.id] = [int(c["year"]) for c in by_year if c.get("warn")]
        summary, by_date = horizon_ic(
            scores.to_numpy(float),
            fwd.to_numpy(float),
            horizon,
            every_bars=every_bars,
            n_quantiles=opts.n_quantiles,
            min_names=min_names,
        )
        ic = pd.Series(by_date, index=sampled)
        post = next(
            (
                p.mean_ic
                for p in period_ics(factor, scores, fwd, ic, opts, lags)
                if p.period == "post_publication"
            ),
            None,
        )
        stats.append((factor, summary.n_dates, summary.mean_ic, summary.t_stat_hac, post))
        _log.debug("factor.bench.scored", factor=factor.id, ic=summary.mean_ic)
    rows = [replace(r, delisted_gap_years=gaps.get(r.factor_id, [])) for r in label_rows(stats, q)]
    return BenchResult(**base, rows=rows, evidence=_bench_evidence(factors, lake, request))


def _bench_evidence(factors: Sequence[Factor], lake: Any, request: PanelRequest) -> dict[str, Any]:
    """One evidence report over every table the benched factors read."""
    from stonks.lab.evidence import evidence_report, reads_evidence

    tables = sorted({t for f in factors for t in (getattr(f, "tables", ()) or ())})
    if not reads_evidence(tables):
        return {}
    try:
        report = evidence_report(lake, request.universe, request.start, request.end, tables=tables)
    except Exception as exc:  # a lake without these tables
        _log.warning("factor.bench.evidence_failed", error=str(exc))
        return {}
    return report.to_dict()


def record_bench(ledger: TrialLedger, result: BenchResult) -> BenchResult:
    """Count every benched factor as one trial in the ``factor_bench``
    family. The score is the IC turned by the factor's direction."""
    spec = LabRunSpec(
        strategy_class=BENCH_CLASS,
        hypothesis="each factor ranks forward returns in the direction it states",
        tuner="factor_bench",
        objective=f"ic_h{result.horizon}",
        budget=len(result.rows),
        dataset={
            "window": list(result.window),
            "interval": result.interval,
            "universe_id": result.universe_id,
            "n_tickers": result.n_tickers,
            "q": result.q,
        },
        family=BENCH_FAMILY,
    )
    trials = [
        TrialRecord(
            trial_index=i,
            params={"factor": row.factor_id, "label": row.label},
            score=row.mean_ic * row.direction,
            n_bars=row.n_dates,
        )
        for i, row in enumerate(result.rows)
    ]
    verdict = "pass" if any(r.label == "alive" for r in result.rows) else "fail"
    run_id = ledger.record_run(spec, trials, verdict=verdict)
    total = ledger.n_trials_family(BENCH_FAMILY)
    return replace(result, run_id=run_id, n_trials_family=total)

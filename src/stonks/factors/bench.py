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

Next to its label each factor carries what a person needs to judge it. These
figures are turned by the factor's direction, so above 0 means it worked as
it claims:

- its score at other horizons and in each calendar year at the main one;
- with a cost model, what the best less the worst fifth earned a year before
  and after costs, the tear sheet's own figure
  (:class:`~stonks.factors.tearsheet.SpreadAfterCosts`);
- the factors most like it (:mod:`stonks.factors.likeness`), and the groups
  of factors that make the same bet.

Only the main horizon is tested and labelled. The others are there to read.
A factor that cannot be computed is ``n/a`` with a note, and the rest go on.

Every factor benched is one trial in the trial ledger (:mod:`stonks.lab.trials`),
all in the research family ``factor_bench``, so the count of factors ever
looked at survives across runs and later tests can deflate for it.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal

import numpy as np
import pandas as pd

from stonks.backtest.costs import CostModelSettings
from stonks.core.cancel import checkpoint
from stonks.core.json_safe import json_safe
from stonks.core.progress import step
from stonks.factors.base import Factor
from stonks.factors.engine import PanelRequest
from stonks.factors.likeness import alike_groups, likeness_dates, likeness_matrix, rank_rows
from stonks.factors.panels import FactorEngine
from stonks.factors.tearsheet import (
    TearSheetOptions,
    calendar_of,
    data_evidence,
    forward_panels,
    period_ics,
    spread_after_costs,
)
from stonks.features.forward_returns import NoSharedTimeError
from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.logging import get_logger
from stonks.stats.cross_section import MIN_UNIVERSE, horizon_ic, overlap_lags
from stonks.stats.multiple_testing import benjamini_hochberg

__all__ = [
    "BENCH_FAMILY",
    "BenchCosts",
    "BenchGroup",
    "BenchHorizon",
    "BenchNear",
    "BenchResult",
    "BenchRow",
    "BenchYear",
    "factor_bench",
    "record_bench",
]

_log = get_logger("stonks.factors.bench")

#: The trial-ledger family every bench run belongs to.
BENCH_FAMILY = "factor_bench"
BENCH_CLASS = "stonks.factors.bench:FactorBench"

Label = Literal["alive", "reversed", "dead", "n/a"]
#: The order people read the labels in.
LABELS: tuple[Label, ...] = ("alive", "reversed", "dead", "n/a")
#: How many of the most alike factors each row names.
_NEAREST = 3
_NOT_COMPUTED = "This factor could not be computed on these names."


@dataclass(frozen=True)
class BenchHorizon:
    """The score this many bars ahead, turned by the factor's direction."""

    horizon: int
    n_dates: int
    score: float
    t_stat: float


@dataclass(frozen=True)
class BenchYear:
    """The score of one calendar year at the main horizon."""

    year: int
    n_dates: int
    score: float


@dataclass(frozen=True)
class BenchCosts:
    """The best less the worst fifth of the names, held ``every_bars`` bars
    at a time, as yearly returns before and after costs."""

    gross_annual: float
    costs_annual: float
    net_annual: float
    net_t: float
    #: Half spread plus fees of one small trade, in bps of its notional.
    one_way_bps: float


@dataclass(frozen=True)
class BenchNear:
    factor_id: str
    #: From -1 (ranks the names the other way round) to 1 (the same way).
    likeness: float


@dataclass(frozen=True)
class BenchGroup:
    """Factors that make the same bet, under the best of them."""

    lead: str
    members: list[BenchNear]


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
    #: ``mean_ic`` turned by the direction: above 0 it worked as it claims.
    score: float = math.nan
    description: str = ""
    kind: str = ""
    horizons: list[BenchHorizon] = field(default_factory=list)
    years: list[BenchYear] = field(default_factory=list)
    #: ``None`` without a cost model or with too few periods.
    costs: BenchCosts | None = None
    #: The factors most like it, the most alike (or opposite) first.
    nearest: list[BenchNear] = field(default_factory=list)
    #: Why there is no score, for a factor that could not be computed.
    note: str = ""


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
    #: Every horizon scored, the main one included.
    horizons: list[int] = field(default_factory=list)
    #: The factors that make the same bet.
    groups: list[BenchGroup] = field(default_factory=list)
    #: On how many dates the factors were compared with each other.
    likeness_dates: int = 0
    status: str = "ok"
    note: str = ""
    #: The trial-ledger run, once recorded.
    run_id: str | None = None
    #: Factors benched in every run so far, this one included.
    n_trials_family: int = 0
    #: How point in time the statements and estimates the factors read are,
    #: per year (REQ-LEAD-HIST-2 and -4, ``EvidenceReport.to_dict``).
    evidence: dict[str, Any] = field(default_factory=dict)
    #: The lockbox's first day when the window was cut to end before it.
    lockbox_start: str | None = None

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = dict.fromkeys(LABELS, 0)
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


@dataclass(frozen=True)
class _Scored:
    """One factor's figures before the labels, which need every factor."""

    n_dates: int = 0
    mean_ic: float = math.nan
    t_stat: float = math.nan
    post_publication: float | None = None
    extras: dict[str, Any] = field(default_factory=dict)


def factor_bench(
    factors: Sequence[Factor],
    lake: Any,
    request: PanelRequest,
    *,
    horizon: int = 21,
    horizons: Sequence[int] = (),
    every_bars: int = 5,
    q: float = 0.1,
    min_names: int = 5,
    engine: FactorEngine | None = None,
    costs: CostModelSettings | None = None,
) -> BenchResult:
    """Score ``factors`` over ``request`` and label each (module doc).
    ``horizon`` is the one tested, ``horizons`` more to show beside it."""
    if not 0 < q < 1:
        raise ValueError("q must be between 0 and 1")
    opts = TearSheetOptions(
        horizons=(*horizons, horizon), every_bars=every_bars, min_names=min_names
    )
    base: dict[str, Any] = {
        "window": (request.start.isoformat(), request.end.isoformat()),
        "interval": request.interval.code,
        "universe_id": request.universe_id,
        "n_tickers": len(request.universe),
        "horizon": horizon,
        "horizons": list(opts.horizons),
        "every_bars": every_bars,
        "q": q,
    }
    if len(request.universe) < MIN_UNIVERSE:
        note = f"needs at least {MIN_UNIVERSE} tickers, got {len(request.universe)}"
        return BenchResult(**base, status="n/a", note=note)
    engine = engine or FactorEngine(lake)
    try:
        with step("prices", "Reading prices", weight=1):
            forward = forward_panels(lake, request, opts.horizons, every_bars)
    except NoSharedTimeError as exc:
        return BenchResult(**base, status="n/a", note=str(exc))
    sampled = forward.dates
    if sampled.empty:
        return BenchResult(**base, status="n/a", note="no bars in the window")
    ahead = forward.by_horizon
    asset_class, bars_year = calendar_of(lake, request, mixed=forward.mixed)
    compared = likeness_dates(len(sampled), len(factors), len(request.universe))

    panels = _each_panel(engine, factors, request, sampled)

    def score(factor: Factor) -> tuple[_Scored, np.ndarray]:
        scores = panels(factor).reindex(index=sampled, columns=list(request.universe))
        _, by_year = data_evidence(
            factor,
            lake,
            request,
            scores,
            sectors=False,
            report=False,
            present=ahead[horizon].notna(),
        )
        turn = factor.direction
        summaries, ic = [], pd.Series(dtype=float)
        for h in opts.horizons:
            summary, by_date = horizon_ic(
                scores.to_numpy(float),
                ahead[h].to_numpy(float),
                h,
                every_bars=every_bars,
                n_quantiles=opts.n_quantiles,
                min_names=min_names,
            )
            summaries.append(summary)
            if h == horizon:
                ic = pd.Series(by_date, index=sampled)
        main = summaries[opts.horizons.index(horizon)]
        lags = overlap_lags(horizon, every_bars)
        periods = period_ics(factor, scores, ahead[horizon], ic, opts, lags)
        post = next((p.mean_ic for p in periods if p.period == "post_publication"), None)
        net = (
            spread_after_costs(scores, ahead[every_bars], opts, turn, costs, asset_class, bars_year)
            if costs is not None
            else None
        )
        extras = {
            "delisted_gap_years": [int(c["year"]) for c in by_year if c.get("warn")],
            "horizons": [
                BenchHorizon(s.horizon, s.n_dates, s.mean_ic * turn, s.t_stat_hac * turn)
                for s in summaries
            ],
            "years": _by_year(ic, turn),
            "costs": None
            if net is None
            else BenchCosts(
                gross_annual=net.gross_mean * net.periods_per_year,
                costs_annual=net.costs_mean * net.periods_per_year,
                net_annual=net.net_annual,
                net_t=net.net_t,
                one_way_bps=net.one_way_bps,
            ),
        }
        found = _Scored(main.n_dates, main.mean_ic, main.t_stat_hac, post, extras)
        return found, rank_rows(scores.to_numpy(float)[compared], turn)

    scored: list[_Scored] = []
    ranks: list[np.ndarray] = []
    with step(
        "factors", "Scoring the factors", total=len(factors), unit="factor", weight=8
    ) as progress:
        for factor in factors:
            checkpoint()
            progress.detail(factor.id[:80])
            try:
                found, rank = score(factor)
            except Exception as exc:
                checkpoint()  # a cancel cuts the running query short
                _log.warning("factor.bench.factor_failed", factor=factor.id, error=str(exc))
                found = _Scored(extras={"note": _NOT_COMPUTED})
                rank = np.full((len(compared), len(request.universe)), np.nan, np.float32)
            scored.append(found)
            ranks.append(rank)
            progress.advance()
    checkpoint()  # an interrupted read may look like missing data
    rows = [
        replace(
            row,
            score=row.mean_ic * factor.direction,
            description=factor.description,
            kind=factor.kind,
            **found.extras,
        )
        for row, factor, found in zip(
            label_rows(
                [
                    (f, s.n_dates, s.mean_ic, s.t_stat, s.post_publication)
                    for f, s in zip(factors, scored, strict=True)
                ],
                q,
            ),
            factors,
            scored,
            strict=True,
        )
    ]
    with step("likeness", "Comparing the factors", weight=1):
        rows, groups = _alike(rows, likeness_matrix(ranks, min_names=min_names))
    return BenchResult(
        **base,
        rows=rows,
        groups=groups,
        likeness_dates=len(compared),
        evidence=_bench_evidence(factors, lake, request),
    )


def _each_panel(
    engine: FactorEngine, factors: Sequence[Factor], request: PanelRequest, dates: pd.DatetimeIndex
) -> Callable[[Factor], pd.DataFrame]:
    """The panels of ``factors``, asked for in their order, from shared
    reads. When a shared read fails, each factor left is read alone, so a
    factor that cannot be computed never takes another with it."""
    shared = engine.panels(factors, request, dates=dates)
    together = True

    def panel(factor: Factor) -> pd.DataFrame:
        nonlocal together
        if together:
            try:
                return next(shared)
            except Exception as exc:
                checkpoint()  # a cancel cuts the running query short
                _log.info("factor.bench.read_alone", factor=factor.id, error=str(exc))
                together = False
        return engine.panel(factor, request, dates=dates)

    return panel


def _by_year(ic: pd.Series, turn: int) -> list[BenchYear]:
    known = ic.dropna()
    years = pd.DatetimeIndex(known.index).year
    return [
        BenchYear(year, len(one), float(one.mean()) * turn)
        for year in sorted({int(y) for y in years})
        if len(one := known[years == year])
    ]


def _alike(rows: list[BenchRow], likeness: np.ndarray) -> tuple[list[BenchRow], list[BenchGroup]]:
    """Each row with the factors most like it, and the groups that make the
    same bet, the best factor of each leading."""

    def near(i: int, j: int) -> BenchNear:
        return BenchNear(rows[j].factor_id, float(likeness[i, j]))

    out = []
    for i, row in enumerate(rows):
        others = [j for j in range(len(rows)) if j != i and math.isfinite(likeness[i, j])]
        others.sort(key=lambda j: -abs(likeness[i, j]))
        out.append(replace(row, nearest=[near(i, j) for j in others[:_NEAREST]]))
    best = sorted(
        (i for i, row in enumerate(rows) if row.label != "n/a"),
        key=lambda i: (LABELS.index(rows[i].label), -abs(rows[i].t_stat_hac)),
    )
    groups = [
        BenchGroup(rows[lead].factor_id, [near(lead, j) for j in members])
        for lead, members in alike_groups(best, likeness)
    ]
    return out, groups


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


def record_bench(
    ledger: TrialLedger, result: BenchResult, *, job_id: str | None = None
) -> BenchResult:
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
        job_id=job_id,
    )
    trials = [
        TrialRecord(
            trial_index=i,
            params={"factor": row.factor_id, "label": row.label},
            score=row.score,
            n_bars=row.n_dates,
        )
        for i, row in enumerate(result.rows)
    ]
    verdict = "pass" if any(r.label == "alive" for r in result.rows) else "fail"
    run_id = ledger.record_run(spec, trials, verdict=verdict)
    total = ledger.n_trials_family(BENCH_FAMILY)
    return replace(result, run_id=run_id, n_trials_family=total)

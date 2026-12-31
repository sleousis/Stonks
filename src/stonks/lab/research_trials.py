"""Looks at the data that count as trials (P2).

Looking at a signal's IC and then tuning, or reading many factor tear
sheets one by one, is a search too. So each such look is recorded in the
trial ledger as a one-trial run:

- a signal IC run (owner LAB6, REQ-LAB-SIG-6) under its strategy class,
  so the class's trial count (deflated Sharpe, PBO) includes it;
- a factor tear sheet (owner UNIV4, REQ-UNIV-FAC-12) in the factor bench's
  family, so the bench's FDR count includes it;
- a rank test (REQ-LEAD-RANK-7) in the same family: its score is the top
  bucket's yearly return less the bottom bucket's, after costs.
  :func:`count_rank_tests` counts a factor's rank tests, so a result can
  show how many were tried beside its return (REQ-LEAD-RANK-8). A saved
  ranking system counts with its copies: the trial keeps the id of the
  system they all come from (:func:`count_system_tests`).

The run carries the job id, so the person who ran it is the job's owner.
The trial's score is the IC at the look's main horizon; a look with no IC
(``n/a``) is a failed trial and still counts. The verdict records how the
look ended: ``pass`` when it produced an IC, ``error`` when it did not.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stonks.factors.bench import BENCH_FAMILY
from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord

__all__ = [
    "RANK_TEST_CLASS",
    "RANK_TEST_TUNER",
    "SIGNAL_IC_TUNER",
    "TEARSHEET_CLASS",
    "TEARSHEET_TUNER",
    "count_rank_tests",
    "count_system_tests",
    "record_factor_tearsheet",
    "record_rank_test",
    "record_signal_ic",
]

#: The ledger's ``tuner`` of a signal IC look.
SIGNAL_IC_TUNER = "signal_ic"
#: The ledger's ``tuner`` and strategy class of a factor tear sheet.
TEARSHEET_TUNER = "factor_tearsheet"
TEARSHEET_CLASS = "stonks.factors.tearsheet:FactorTearSheet"
#: The ledger's ``tuner`` and strategy class of a rank test.
RANK_TEST_TUNER = "rank_test"
RANK_TEST_CLASS = "stonks.lab.rank_test:RankTestResult"


def _score(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def record_signal_ic(
    ledger: TrialLedger,
    strategy_class: str,
    result: Mapping[str, Any],
    *,
    params: Mapping[str, Any] | None = None,
    interval: str = "1d",
    job_id: str | None = None,
) -> str:
    """One trial in ``strategy_class``'s ledger for a signal IC result
    (:meth:`SignalICResult.to_dict`). Returns the ledger run id."""
    horizon = result.get("ic_horizon")
    spec = LabRunSpec(
        strategy_class=strategy_class,
        tuner=SIGNAL_IC_TUNER,
        objective=f"ic_h{horizon}" if horizon else "ic",
        budget=1,
        dataset={
            "window": list(result.get("window") or []),
            "interval": interval,
            "n_tickers": result.get("n_tickers"),
            "every_bars": result.get("every_bars"),
        },
        job_id=job_id,
    )
    trial = TrialRecord(
        trial_index=0,
        params=dict(params or {}),
        score=_score(result.get("ic_estimate")),
        n_bars=result.get("n_dates"),
    )
    verdict = "pass" if result.get("status") == "ok" and trial.status == "ok" else "error"
    return ledger.record_run(spec, [trial], verdict=verdict)


def record_factor_tearsheet(
    ledger: TrialLedger, sheet: Mapping[str, Any], *, job_id: str | None = None
) -> str:
    """One trial in the factor bench's family for a tear sheet
    (:meth:`FactorTearSheet.to_dict`). The score is the IC at the sheet's
    main horizon, turned by the factor's direction. Returns the run id."""
    factor = dict(sheet.get("factor") or {})
    horizon = sheet.get("ic_horizon")
    mean_ic = next(
        (h.get("mean_ic") for h in sheet.get("horizons") or [] if h.get("horizon") == horizon),
        None,
    )
    direction = factor.get("direction") or 1
    spec = LabRunSpec(
        strategy_class=TEARSHEET_CLASS,
        hypothesis=factor.get("hypothesis") or None,
        tuner=TEARSHEET_TUNER,
        objective=f"ic_h{horizon}" if horizon else "ic",
        budget=1,
        dataset={
            "window": list(sheet.get("window") or []),
            "interval": sheet.get("interval"),
            "universe_id": sheet.get("universe_id"),
            "n_tickers": sheet.get("n_tickers"),
        },
        family=BENCH_FAMILY,
        job_id=job_id,
    )
    trial = TrialRecord(
        trial_index=0,
        params={"factor": factor.get("id"), "expression": factor.get("expression")},
        score=_score(mean_ic) * float(direction),
        n_bars=sheet.get("n_dates"),
    )
    verdict = "pass" if sheet.get("status") == "ok" and trial.status == "ok" else "error"
    return ledger.record_run(spec, [trial], verdict=verdict)


def record_rank_test(
    ledger: TrialLedger,
    factor: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    universe_id: str | None = None,
    n_tickers: int | None = None,
    every_bars: int | None = None,
    job_id: str | None = None,
    manifest: Mapping[str, Any] | None = None,
    system: str | None = None,
) -> str:
    """One trial in the factor bench's family for a rank test
    (:meth:`RankTestResult.to_dict`). The score is the whole window's
    top-minus-bottom yearly return after costs (already turned by the
    factor's direction). A test with no result is a failed trial and still
    counts. ``manifest`` is what a rerun needs (REQ-LEAD-RANK-10,
    :mod:`stonks.lab.rank_test_verify`). ``system``: for a saved ranking
    system, the id its copies share. Returns the run id."""
    spread = dict(result.get("spread") or {})
    spec = LabRunSpec(
        strategy_class=RANK_TEST_CLASS,
        hypothesis=factor.get("hypothesis") or None,
        tuner=RANK_TEST_TUNER,
        objective="bucket_spread",
        budget=1,
        dataset={
            "window": list(result.get("window") or []),
            "universe_id": universe_id,
            "n_tickers": n_tickers,
            "every_bars": every_bars,
            "n_buckets": result.get("n_buckets"),
        },
        family=BENCH_FAMILY,
        job_id=job_id,
        manifest=dict(manifest or {}),
    )
    trial = TrialRecord(
        trial_index=0,
        params={
            "factor": factor.get("id"),
            "expression": factor.get("expression"),
            "n_buckets": result.get("n_buckets"),
        }
        | ({} if system is None else {"system": system}),
        score=_score(spread.get("whole")),
        n_bars=result.get("n_decisions"),
    )
    verdict = "pass" if result.get("status") == "ok" and trial.status == "ok" else "error"
    return ledger.record_run(spec, [trial], verdict=verdict)


def count_rank_tests(state: Any, factor_id: str) -> int:
    """Rank tests of ``factor_id`` in the ledger, failed ones included:
    every changed window, universe or bucket count is one more look (P2)."""
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM lab_trials t JOIN lab_runs r ON r.id = t.run_id"
        " WHERE r.tuner = ? AND r.strategy_class = ?"
        " AND json_extract(t.params_json, '$.factor') = ?",
        [RANK_TEST_TUNER, RANK_TEST_CLASS, factor_id],
    )
    return int(rows[0][0]) if rows else 0


def count_system_tests(state: Any, origin_id: str) -> int:
    """Rank tests of a ranking system and all its copies, failed ones
    included: a change of its factors, weights, scope or buckets is one more
    look at the same idea (P2, REQ-LEAD-RANK-8)."""
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM lab_trials t JOIN lab_runs r ON r.id = t.run_id"
        " WHERE r.tuner = ? AND r.strategy_class = ?"
        " AND json_extract(t.params_json, '$.system') = ?",
        [RANK_TEST_TUNER, RANK_TEST_CLASS, origin_id],
    )
    return int(rows[0][0]) if rows else 0

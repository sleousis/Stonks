"""The report of an ``investments_swing`` entry (design 6.3).

- :func:`verdicts`: four separate verdicts, swing framework, oversold
  rebound, breakout and Minervini, each ``pass``, ``fail`` or
  ``unavailable`` with its reasons (R-1154-1). They never merge into one
  score (R-1651-1 keeps evidence families apart in the ranking).
- Missing data is ``unavailable``: it never passes and never fails a gate
  (R-1330-1, R-3005-1).
- :func:`decision_context`: what an order carries (R-1641-1, R-3201-1):
  the setup and its label (supplementary setups are never called initial
  breakouts, R-1710-1), the plan's entry, maximum entry, stop, targets and
  R, the gate states, the watch status and, with ``report_evidence``, the
  evidence that ranked it. JSON-safe values only.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from typing import Any

import numpy as np

from stonks.strategies.examples._swing_types import Evidence, GateResult, Plan

__all__ = ["VERDICTS", "decision_context", "json_safe", "verdicts"]

#: The four verdicts, in report order (R-1154-1).
VERDICTS = ("swing_framework", "breakout", "oversold_rebound", "minervini")
_BREAKOUT_FAMILIES = frozenset({"breakout", "retest"})
_DEPTH = 6


def json_safe(value: Any, depth: int = 0) -> Any:
    """``value`` as JSON types: numpy scalars as Python numbers, NaN and
    infinities as ``None``, tuples as lists, :class:`GateResult` and other
    dataclasses as dicts. Deeper than a few levels becomes its text."""
    if depth > _DEPTH:
        return str(value)
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, int | np.integer):
        return int(value)
    if isinstance(value, float | np.floating):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, Mapping):
        return {str(k): json_safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset | np.ndarray):
        return [json_safe(v, depth + 1) for v in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: json_safe(getattr(value, f.name), depth + 1) for f in fields(value)}
    return str(value)


def _verdict(state: str, *reasons: str) -> dict[str, Any]:
    return {"state": state, "reasons": [r for r in reasons if r]}


def _minervini(results: Mapping[str, GateResult]) -> dict[str, Any]:
    """Pass when every condition passes, fail when any fails, else
    unavailable (a condition without data)."""
    if not results:
        return _verdict("unavailable", "no assessment")
    failed = [f"{k}: {r.note}".rstrip(": ") for k, r in results.items() if r.state == "fail"]
    if failed:
        return _verdict("fail", *failed)
    missing = [k for k, r in results.items() if r.state not in ("pass", "n/a")]
    if missing:
        return _verdict("unavailable", *(f"{k}: no data" for k in missing))
    return _verdict("pass")


def verdicts(
    plan: Plan, evidence: Evidence, gates: Mapping[str, GateResult], params: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """The four verdicts of an entry that triggered ``plan`` (R-1154-1)."""
    out: dict[str, dict[str, Any]] = {}
    failed = [f"{name}: {g.note or g.value}" for name, g in gates.items() if g.state == "fail"]
    waiting = [name for name, g in gates.items() if g.state == "wait"]
    if failed:
        out["swing_framework"] = _verdict("fail", *failed)
    elif waiting:
        out["swing_framework"] = _verdict("fail", *(f"{w}: waiting" for w in waiting))
    else:
        out["swing_framework"] = _verdict("pass", f"{plan.setup}: {plan.label}")
    if plan.family in _BREAKOUT_FAMILIES:
        out["breakout"] = _verdict("pass", plan.label)
    else:
        out["breakout"] = _verdict("fail", f"no breakout setup triggered ({plan.setup})")
    if plan.family == "rebound":
        out["oversold_rebound"] = _verdict("pass", plan.label)
    else:
        out["oversold_rebound"] = _verdict("fail", f"no rebound setup triggered ({plan.setup})")
    out["minervini"] = _minervini(evidence.minervini)
    return {k: out[k] for k in VERDICTS}


def decision_context(
    *,
    ticker: str,
    plan: Plan,
    multiplier: float,
    score: float,
    evidence: Evidence | None,
    verdicts: Mapping[str, Any],
    gates: Mapping[str, GateResult],
    status: str | None,
    params: Mapping[str, Any],
) -> dict[str, Any]:
    """What a buy order of ``plan`` carries (R-1641-1, R-3201-1)."""
    ctx: dict[str, Any] = {
        "strategy": "investments_swing",
        "ticker": ticker,
        "setup": plan.setup,
        "family": plan.family,
        "label": plan.label,
        "entry": plan.entry,
        "max_entry": plan.max_entry,
        "stop": plan.stop,
        "targets": list(plan.targets),
        "pivot": plan.pivot,
        "reward_risk": plan.reward_risk(plan.max_entry),
        "multiplier": multiplier,
        "score": score,
        "status": status,
        "exit_plan": plan.exit_plan,
        "gates": {k: json_safe(g) for k, g in gates.items()},
        "verdicts": dict(verdicts),
        "alternates": [a.setup for a in plan.alternates],
    }
    if bool(params.get("report_evidence", False)):
        ctx["plan_evidence"] = dict(plan.evidence)
        if evidence is not None:
            ctx["evidence"] = {
                "rs_rank": evidence.rs_rank,
                "strength": evidence.strength,
                "sector": evidence.sector,
                "flow": evidence.flow,
                "ownership": evidence.ownership,
                "business": evidence.business,
                "catalyst": evidence.catalyst,
                "minervini": evidence.minervini,
                "events": evidence.events,
            }
    return json_safe(ctx)

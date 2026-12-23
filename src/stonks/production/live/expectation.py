"""The frozen expectation of a real-money portfolio (REQ-LEAD-GAP-5).

The move to ``live_small`` stores what the tests expect of the portfolio,
before its first real order: the strategy versions it follows with their
weights and settings, the expected yearly return range, the worst expected
drop, turnover and cost. Nobody can change it afterwards: the table refuses
an update and a delete (``live_expectations``). Every later report shows
the result next to the first expectation, the one the record started with.

Where the numbers come from (each strategy's stored test reports, weighted
by the follow's weight):

- the yearly return range: the Monte Carlo test's 5th and 95th percentile
  one-year return (``mc_trades``: ``p05_return``, ``p95_return``), and the
  out-of-sample growth rate in the middle (``oos``: ``cagr_oos``);
- the worst expected drop: the deepest of the strategies' Monte Carlo 95th
  percentile drops (``p95_max_dd``), never averaged away;
- turnover and cost per year: the out-of-sample backtest
  (``turnover_annual``, ``cost_drag_annual``).

A figure a strategy's tests never recorded is stored as missing and named
in ``missing``, never as zero.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.core.protocols import SurvivalReport
from stonks.store.state import SqliteState

TABLE = "live_expectations"


@dataclass(frozen=True)
class ExpectedStrategy:
    strategy_id: str
    weight: float
    mode: str
    #: The live model version (``None``: a strategy with no fitted versions).
    version: int | None = None
    params: Mapping[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True)
class Expectation:
    portfolio_id: str
    first_day: date
    strategies: tuple[ExpectedStrategy, ...]
    #: The settings at the move: the allocation and the stage gate settings.
    settings: Mapping[str, Any]
    yearly_return_low: float | None
    yearly_return_mid: float | None
    yearly_return_high: float | None
    #: A positive fraction (0.2 is a 20% fall).
    worst_drop: float | None
    turnover_annual: float | None
    cost_annual: float | None
    #: What the tests never recorded, in words.
    missing: tuple[str, ...] = ()
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["first_day"] = self.first_day.isoformat()
        out["strategies"] = [dict(asdict(s), params=dict(s.params)) for s in self.strategies]
        out["missing"] = list(self.missing)
        return out


def _metric(reports: Sequence[SurvivalReport], test_id: str, key: str) -> float | None:
    report = next((r for r in reversed(reports) if r.test_id == test_id), None)
    if report is None:
        return None
    value = report.metrics.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _weighted(
    values: Sequence[tuple[float, float | None]], what: str, missing: list[str]
) -> float | None:
    """The weighted mean, or ``None`` (named in ``missing``) when any
    strategy lacks it: a part of the book with no figure is not zero."""
    if not values or any(v is None for _, v in values):
        missing.append(what)
        return None
    total = sum(w for w, _ in values)
    if total <= 0:
        missing.append(what)
        return None
    return sum(w * float(v) for w, v in values if v is not None) / total


def build_expectation(
    portfolio_id: str,
    first_day: date,
    strategies: Sequence[tuple[ExpectedStrategy, Sequence[SurvivalReport]]],
    settings: Mapping[str, Any],
) -> Expectation:
    """The expectation from each followed strategy and its stored reports."""
    missing: list[str] = []
    if not strategies:
        missing.append("no strategy is followed")

    def per(test_id: str, key: str) -> list[tuple[float, float | None]]:
        return [(s.weight, _metric(r, test_id, key)) for s, r in strategies]

    drops = [_metric(r, "mc_trades", "p95_max_dd") for _, r in strategies]
    worst = None
    if strategies and all(d is not None for d in drops):
        worst = max(abs(float(d)) for d in drops if d is not None)
    else:
        missing.append("worst expected drop")
    return Expectation(
        portfolio_id=portfolio_id,
        first_day=first_day,
        strategies=tuple(s for s, _ in strategies),
        settings=dict(settings),
        yearly_return_low=_weighted(per("mc_trades", "p05_return"), "low yearly return", missing),
        yearly_return_mid=_weighted(per("oos", "cagr_oos"), "middle yearly return", missing),
        yearly_return_high=_weighted(per("mc_trades", "p95_return"), "high yearly return", missing),
        worst_drop=worst,
        turnover_annual=_weighted(per("oos", "turnover_annual"), "turnover", missing),
        cost_annual=_weighted(per("oos", "cost_drag_annual"), "cost", missing),
        missing=tuple(missing),
    )


def freeze_expectation(
    state: SqliteState,
    expectation: Expectation,
    *,
    stage_change_id: int | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> int:
    """Store ``expectation`` for good and return its id."""
    cur = state.execute(
        f"INSERT INTO {TABLE} (portfolio_id, stage_change_id, first_day, expectation_json,"
        " created_at) VALUES (?, ?, ?, ?, ?)",
        [
            expectation.portfolio_id,
            stage_change_id,
            expectation.first_day.isoformat(),
            json.dumps(expectation.as_dict(), sort_keys=True, default=str),
            iso_now(clock),
        ],
    )
    return int(cur.lastrowid or 0)


def frozen_expectations(state: SqliteState, portfolio_id: str) -> list[Expectation]:
    """Every expectation stored for the portfolio, oldest first. The first
    is the one its record started with."""
    rows = state.sql(
        f"SELECT expectation_json, created_at FROM {TABLE} WHERE portfolio_id = ? ORDER BY id",
        [portfolio_id],
    )
    return [_load(json.loads(r["expectation_json"]), r["created_at"]) for r in rows]


def _load(raw: Mapping[str, Any], created_at: str) -> Expectation:
    return Expectation(
        portfolio_id=raw["portfolio_id"],
        first_day=date.fromisoformat(raw["first_day"]),
        strategies=tuple(
            ExpectedStrategy(
                strategy_id=s["strategy_id"],
                weight=float(s["weight"]),
                mode=s["mode"],
                version=s.get("version"),
                params=s.get("params") or {},
            )
            for s in raw.get("strategies", [])
        ),
        settings=raw.get("settings") or {},
        yearly_return_low=raw.get("yearly_return_low"),
        yearly_return_mid=raw.get("yearly_return_mid"),
        yearly_return_high=raw.get("yearly_return_high"),
        worst_drop=raw.get("worst_drop"),
        turnover_annual=raw.get("turnover_annual"),
        cost_annual=raw.get("cost_annual"),
        missing=tuple(raw.get("missing") or ()),
        created_at=created_at,
    )

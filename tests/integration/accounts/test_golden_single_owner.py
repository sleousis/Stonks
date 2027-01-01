"""Golden single-owner test (design section 3): upgrading an existing
database to the accounts schema changes nothing the tick, P&L or reports
produce.

Two identical installs trade the same days. One stays on the pre-accounts
schema (009); the other is migrated to 010 between its first and second
tick. Every tick result, ledger row (orders, fills, snapshots, shadow books,
tick runs), the P&L series and the rendered HTML report must be identical,
byte for byte. The one exception is the panel of an approved strategy: it
reads the strategy's own sleeve (REQ-STRAT-GATE-17), which only the upgraded
install keeps, so the sleeves are checked on their own. The risk limits of a
run are compared in full, wherever each schema keeps them.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from stonks.config import GoLivePolicy
from stonks.core.protocols import SurvivalReport
from stonks.production import shadow as shadow_mod
from stonks.production import tick as tick_mod
from stonks.production.golive import load_paper_period
from stonks.production.pnl import load_pnl
from stonks.production.risk import RiskPolicy
from stonks.production.risk_limit_sets import with_limits
from stonks.production.risk_metrics import PORTFOLIO_BOOK
from stonks.production.tick import TickSettings, run_tick
from stonks.registry import artifact as artifact_mod
from stonks.registry import store as registry_mod
from stonks.registry.store import StrategyRegistry
from stonks.reporting.data import build_report
from stonks.reporting.render import render_html
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from stonks.strategies.examples.momentum import Momentum
from tests.fixtures.governance import seed_status
from tests.integration.accounts.legacy import legacy_state, migrate_to_current, register_legacy

FIXED_NOW = "2026-03-21T12:00:00+00:00"
DAYS = [date(2026, 3, 16), date(2026, 3, 18), date(2026, 3, 20), date(2026, 3, 24)]

#: Status changes applied before tick ``i`` (after the upgrade for i >= 1).
STATUS_PLAN = {
    1: [("bh_down", "active")],
    2: [("bh_down", "retired"), ("bh_flat", "active")],
    3: [("bh_flat", "retired")],
}

# The pre-accounts columns of each ledger table: what today's code reads.
LEDGER = {
    "orders": "client_id, tick_id, strategy_id, ticker, side, quantity, order_type,"
    " limit_price, status, status_reason, broker_order_id, created_at, updated_at",
    "fills": "id, order_client_id, ticker, quantity, price, fee, filled_at",
    "portfolio_snapshots": "id, tick_id, as_of, taken_at, cash, positions_json, total_value",
    "shadow_decisions": "id, tick_id, strategy_id, as_of, ticker, side, quantity, price, status,"
    " created_at",
    "shadow_portfolio_snapshots": "*",
    "tick_runs": "id, started_at, finished_at, status, summary_json",
}


class _TickIds:
    """Deterministic tick ids (``tick_<as_of>_<n>``), restarted per install."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, as_of: date) -> str:
        self.n += 1
        return f"tick_{as_of.isoformat()}_{self.n}"


@pytest.fixture
def tick_ids(monkeypatch) -> _TickIds:
    """Pin wall clocks and random tick ids so two installs can be compared."""
    ids = _TickIds()
    monkeypatch.setattr(tick_mod, "_new_tick_id", ids)
    monkeypatch.setattr(tick_mod, "perf_counter", lambda: 0.0)  # phase timings
    for mod in (tick_mod, shadow_mod, registry_mod, artifact_mod):
        monkeypatch.setattr(mod, "_iso_now", lambda: FIXED_NOW)
    return ids


def _install(root: Path, monkeypatch) -> tuple[SqliteState, StrategyRegistry]:
    state = legacy_state(root / "state.sqlite", monkeypatch)
    registry = StrategyRegistry(state=state, artifacts_dir=root / "artifacts")
    reports = [SurvivalReport(test_id="oos", passed=True, metrics={"sharpe_oos": 1.0})]
    for sid, strategy, status in [
        ("mom", Momentum({"lookback_days": 5, "threshold": 0.0, "allocation": 0.3}), "active"),
        ("bh_down", BuyAndHold({"ticker": "DOWN.US", "allocation": 0.3}), "shadow"),
        ("bh_flat", BuyAndHold({"ticker": "FLAT.US", "allocation": 0.5}), "shadow"),
    ]:
        register_legacy(state, root / "artifacts", strategy, reports, strategy_id=sid)
        if status != "shadow":
            seed_status(registry, sid, status)
    return state, registry


def _result(state: SqliteState, result: tick_mod.TickResult) -> dict:
    """A run's result with its risk limits in full: the old schema keeps them
    in the summary, today's stores each set once and names it."""
    out = dataclasses.asdict(result)
    for book in out["portfolios"]:
        book["summary"] = with_limits(state, book["summary"])
    return out


def _snapshot(state: SqliteState, registry: StrategyRegistry) -> dict:
    out: dict = {}
    for table, cols in LEDGER.items():
        rows = state.sql(f"SELECT {cols} FROM {table} ORDER BY rowid")
        # Compare the legacy columns only; the migration adds new ones.
        legacy = [c.strip() for c in cols.split(",")] if cols != "*" else None
        out[table] = [
            tuple(r[c] for c in legacy) if legacy else tuple(dict(r).items()) for r in rows
        ]
    out["tick_runs"] = [
        (*row, json.dumps(with_limits(state, json.loads(summary)), sort_keys=True))
        for *row, summary in out["tick_runs"]
    ]
    out["pnl"] = [dataclasses.astuple(r) for r in load_pnl(state)]
    report = build_report(
        state,
        registry,
        GoLivePolicy(),
        strategy_ids=[h.id for h in registry.list_all() if h.status != "active"],
        now=datetime.fromisoformat(FIXED_NOW).astimezone(UTC),
    )
    out["report_html"] = render_html(report)
    out["sleeve_days"] = [r.day for r in load_paper_period(state, registry, "mom").rows]
    return out


def _scenario(root: Path, lake, monkeypatch, ids: _TickIds, *, upgrade: bool) -> tuple[list, dict]:
    ids.n = 0
    state, registry = _install(root, monkeypatch)
    settings = TickSettings(
        universe=["UP.US", "FLAT.US", "DOWN.US"],
        threshold=0.0,
        initial_cash=10_000.0,
        slippage_bps=5.0,
        fee_per_trade=1.0,
        risk=RiskPolicy(max_weight_per_ticker=0.5, cash_buffer_fraction=0.02),
    )
    results = []
    for i, day in enumerate(DAYS):
        if upgrade and i == 1:
            migrate_to_current(state)
        # Governance moves between ticks, so every tick after the upgrade trades.
        for sid, status in STATUS_PLAN.get(i, []):
            seed_status(registry, sid, status)
        result = run_tick(state, lake, registry, settings, as_of=day)
        results.append(_result(state, result))
    # A same-day re-run is a no-op either way.
    again = run_tick(state, lake, registry, settings, as_of=DAYS[-1])
    results.append(_result(state, again))
    snap = _snapshot(state, registry)
    if upgrade:
        for table in ("orders", "fills", "portfolio_snapshots"):
            owners = {r[0] for r in state.sql(f"SELECT portfolio_id FROM {table}")}
            assert owners == {"pf_default"}, table
        # Every strategy's holding is its own sleeve from the upgrade on, also
        # what it bought before: the order says whose it is.
        rows = state.sql(
            "SELECT strategy_id, as_of FROM risk_snapshots WHERE strategy_id <> ?", [PORTFOLIO_BOOK]
        )
        assert {(r["strategy_id"], date.fromisoformat(r["as_of"])) for r in rows} == {
            *(("mom", day) for day in DAYS[1:]),
            ("bh_down", DAYS[1]),
            ("bh_down", DAYS[2]),
            ("bh_flat", DAYS[2]),
        }
    state.close()
    return results, snap


def test_upgrade_to_accounts_changes_nothing(tmp_path, lake_trending, monkeypatch, tick_ids):
    legacy_results, legacy = _scenario(
        tmp_path / "legacy", lake_trending, monkeypatch, tick_ids, upgrade=False
    )
    upgraded_results, upgraded = _scenario(
        tmp_path / "upgraded", lake_trending, monkeypatch, tick_ids, upgrade=True
    )

    # The scenario must actually trade after the upgrade, or the comparison
    # proves nothing.
    assert all(r["orders_placed"] > 0 for r in legacy_results[: len(DAYS)])
    assert legacy["orders"] and legacy["fills"] and legacy["shadow_decisions"]
    assert len(legacy["pnl"]) == len(DAYS)

    # The approved strategy bought its holding before the upgrade. Its trial
    # record starts with the upgrade: the old schema has no sleeves, and no
    # sleeve is no record, never the shared book.
    assert legacy.pop("sleeve_days") == []
    assert upgraded.pop("sleeve_days") == DAYS[1:]

    assert upgraded_results == legacy_results
    for key in legacy:
        assert upgraded[key] == legacy[key], key
    assert json.dumps(upgraded, sort_keys=True, default=str) == json.dumps(
        legacy, sort_keys=True, default=str
    )

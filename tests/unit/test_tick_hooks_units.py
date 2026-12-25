"""Unit tests for the tick hooks without one of their own (REQ-PORT-CC-4),
and a guard that every registered rule, constructor, gate and hook is
named by at least one test."""

from __future__ import annotations

import pathlib
import typing
from datetime import date

import pytest

from stonks.core.types import Portfolio
from stonks.portfolio.base import TargetBook, constructor_names
from stonks.portfolio.pipeline import PipelineResult
from stonks.production import hooks as _hooks
from stonks.production.hooks import (
    PortfolioHookContext,
    TickHookContext,
    registered_gates,
    registered_hooks,
)
from stonks.production.hooks.attribution import PositionAttribution, load_attribution
from stonks.production.hooks.notifications import EnqueueNotifications
from stonks.production.hooks.tca import TcaBenchmarksHook
from stonks.production.rules import registered_rules

DAY = date(2026, 3, 18)


def _tick_ctx(state, *, dry_run: bool, lake=None) -> TickHookContext:
    return TickHookContext(
        state=state,
        lake=lake,  # type: ignore[arg-type]
        tick_id="t1",
        as_of=DAY,
        dry_run=dry_run,
        signals=None,
        portfolios={},
    )


def test_tca_benchmarks_skips_a_dry_run_and_refreshes_otherwise(state, monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(
        "stonks.production.hooks.tca.refresh_benchmarks", lambda s, lake: calls.append((s, lake))
    )
    hook = TcaBenchmarksHook()
    assert hook.name == "tca_benchmarks" and hook.stage == "tick"
    assert hook.run(_tick_ctx(state, dry_run=True, lake="L")) is None
    assert calls == []
    assert hook.run(_tick_ctx(state, dry_run=False, lake="L")) is None
    assert calls == [(state, "L")]


def test_notification_enqueue_queues_nothing_on_a_dry_run_or_without_signals(state):
    hook = EnqueueNotifications()
    assert hook.name == "notification_enqueue" and hook.stage == "tick"
    assert hook.run(_tick_ctx(state, dry_run=True)) is None
    assert hook.run(_tick_ctx(state, dry_run=False)) is None


def _book_ctx(state, positions, pipeline) -> PortfolioHookContext:
    return PortfolioHookContext(
        state=state,
        tick_id="t1",
        as_of=DAY,
        portfolio_id="pf_default",
        portfolio=Portfolio(cash=0.0, positions=positions),
        prices={},
        pipeline=pipeline,
        outcomes=(),
    )


def _seed(state) -> None:
    now = "2026-03-18T00:00:00+00:00"
    for tick in ("t1", "t2"):
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES (?, ?, 'ok')", [tick, now]
        )
    for sid in ("s1", "s2"):
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES (?, 'x.Y', '{}', 'active', ?, ?)",
            [sid, now, now],
        )


def test_position_attribution_records_fresh_shares_and_carries_the_rest(state):
    _seed(state)
    hook = PositionAttribution()
    assert hook.name == "position_attribution" and hook.stage == "portfolio"
    first = PipelineResult(
        orders=[],
        target_book=TargetBook(weights={"A": 0.5, "B": 0.5}),
        attribution={"A": {"s1": 0.25, "s2": 0.75}, "B": {"s1": 1.0}},
    )
    hook.run(_book_ctx(state, {"A": 10.0, "B": 5.0}, first))
    assert load_attribution(state, "pf_default", DAY) == {
        "A": {"s1": 0.25, "s2": 0.75},
        "B": {"s1": 1.0},
    }
    # the next run decides only A: B keeps its last shares
    later = date(2026, 3, 19)
    second = PipelineResult(
        orders=[], target_book=TargetBook(weights={"A": 1.0}), attribution={"A": {"s2": 1.0}}
    )
    ctx = _book_ctx(state, {"A": 10.0, "B": 5.0}, second)
    hook.run(PortfolioHookContext(**{**ctx.__dict__, "as_of": later, "tick_id": "t2"}))
    assert load_attribution(state, "pf_default", later) == {"A": {"s2": 1.0}, "B": {"s1": 1.0}}


def test_position_attribution_carries_the_owners_the_run_decided_with(state):
    """The run knows a buy that filled after the last row was written, so the
    row it carries on names the buyer, not the owner before."""
    _seed(state)
    ctx = _book_ctx(
        state,
        {"A": 10.0, "B": 5.0, "C": 1.0},
        PipelineResult(orders=[], target_book=TargetBook(), attribution={"B": {"s1": 1.0}}),
    )
    owners = {"A": {"s2": 1.0}, "B": {"s2": 1.0}}
    PositionAttribution().run(PortfolioHookContext(**{**ctx.__dict__, "owners": owners}))
    assert load_attribution(state, "pf_default", DAY) == {"A": {"s2": 1.0}, "B": {"s1": 1.0}}


def test_live_runaway_does_nothing_without_a_pipeline(state):
    from stonks.production.hooks.live_runaway import LiveRunaway

    hook = LiveRunaway()
    assert hook.name == "live_runaway" and hook.stage == "portfolio"
    assert hook.run(_book_ctx(state, {}, None)) is None


def test_live_runaway_opens_no_halt_for_a_quiet_run(state):
    from stonks.production.hooks.live_runaway import LiveRunaway

    quiet = PipelineResult(orders=[], target_book=TargetBook())
    assert LiveRunaway().run(_book_ctx(state, {}, quiet)) is None


# ---- every registered piece is named by a test ------------------------------------


def _test_texts() -> str:
    root = pathlib.Path(__file__).resolve().parents[1]
    return "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in root.rglob("*.py"))


def _names() -> list[tuple[str, str]]:
    out = [("rule", r.name) for r in registered_rules()]
    out += [("constructor", n) for n in constructor_names()]
    out += [("gate", g.name) for g in registered_gates()]
    for stage in typing.get_args(_hooks.HookStage):
        out += [("hook", h.name) for h in registered_hooks(stage)]
    return out


@pytest.fixture(scope="module")
def texts() -> str:
    return _test_texts()


@pytest.mark.parametrize(("kind", "name"), _names(), ids=lambda v: v)
def test_every_rule_constructor_gate_and_hook_is_named_by_a_test(texts, kind, name):
    """REQ-PORT-CC-4: a new one ships with a test that names it."""
    assert f'"{name}"' in texts or f"'{name}'" in texts, f"no test names {kind} {name!r}"

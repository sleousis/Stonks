"""REQ-PORT-CC-5: every log line from a tick, a halt or a rule carries the
``tick_id``. The tick binds it as a logging context variable, so the gates,
the halts and the risk rules it calls log it from their own loggers."""

from __future__ import annotations

import pytest
import structlog

import tests.integration.test_tick_modes as modes
from stonks.production.hooks.risk_halts import RiskHaltGate
from stonks.production.tick import load_tick_plan, run_tick


@pytest.fixture(autouse=True)
def _clean_fakes():
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()
    yield
    modes.fake.FAKE_BOOKS.clear()
    modes.reset_limiters()


@pytest.fixture
def world(tmp_path, lake_trending):
    w = modes.World(tmp_path, lake_trending)
    yield w
    w.state.close()


def test_the_halt_gate_runs_inside_the_ticks_log_context(world, monkeypatch):
    seen: list[dict] = []
    check = RiskHaltGate.check

    def recording(self, ctx):
        seen.append(dict(structlog.contextvars.get_contextvars()))
        return check(self, ctx)

    monkeypatch.setattr(RiskHaltGate, "check", recording)
    plan = load_tick_plan(world.state, modes.SETTINGS, traders=world.traders)
    result = run_tick(
        world.state,
        world.lake,
        world.registry,
        modes.SETTINGS,
        as_of=modes.DAY1,
        plan=plan,
        dry_run=True,
    )
    assert seen, "the halt gate never ran"
    assert {s.get("tick_id") for s in seen} == {result.tick_id}
    # the context ends with the tick
    assert "tick_id" not in structlog.contextvars.get_contextvars()

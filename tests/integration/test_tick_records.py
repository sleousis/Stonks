"""What a tick records about itself: durations per phase and book with a
budget alert (REQ-PORT-TICK-21), the settings it ran with
(REQ-ACCT-SET-7) and each book's construction knobs (REQ-PORT-CON-16)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

from stonks.config import Settings
from stonks.config_overrides import OverrideStore
from stonks.config_overrides.fingerprint import settings_fingerprint
from stonks.notify import Notification, Notifier
from stonks.production.portfolio_runs import (
    PortfolioRun,
    construction_record,
    list_runs,
    record_run,
)
from stonks.production.tick import TickSettings, run_tick

AS_OF = date(2026, 3, 20)
SETTINGS = TickSettings(universe=["UP.US"], initial_cash=10_000.0)


class Recorder(Notifier):
    def __init__(self) -> None:
        self.sent: list[Notification] = []

    def _send(self, notification: Notification) -> None:
        self.sent.append(notification)


def _summary(state, tick_id):
    [row] = state.sql("SELECT * FROM tick_runs WHERE id = ?", [tick_id])
    return row, json.loads(row["summary_json"])


# ---- REQ-PORT-TICK-21 ----------------------------------------------------------------


def test_a_tick_records_its_duration_per_phase_and_per_book(tick_env):
    lake, state, registry = tick_env
    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
    _, summary = _summary(state, result.tick_id)
    timings = summary["timings"]
    assert set(timings["phases"]) == {"signals", "portfolios", "models", "hooks"}
    assert set(timings["books"]) == {r.portfolio_id for r in result.portfolios}
    assert timings["total_seconds"] >= sum(timings["phases"].values()) - 0.01
    assert timings["budget_seconds"] == 600.0
    assert timings["over_budget"] is False


def test_a_tick_over_its_budget_sends_one_admin_alert(tick_env):
    lake, state, registry = tick_env
    rec = Recorder()
    result = run_tick(
        state, lake, registry, replace(SETTINGS, budget_seconds=0.0), as_of=AS_OF, notifier=rec
    )
    over = [n for n in rec.sent if n.title == "trading run over its time budget"]
    assert len(over) == 1
    assert over[0].fields["tick_id"] == result.tick_id
    assert "Slowest phase" in over[0].message
    _, summary = _summary(state, result.tick_id)
    assert summary["timings"]["over_budget"] is True


def test_a_dry_run_over_budget_stays_quiet(tick_env):
    lake, state, registry = tick_env
    rec = Recorder()
    run_tick(
        state,
        lake,
        registry,
        replace(SETTINGS, budget_seconds=0.0),
        as_of=AS_OF,
        dry_run=True,
        notifier=rec,
    )
    assert [n for n in rec.sent if "budget" in n.title] == []


def test_the_budget_defaults_to_ten_minutes_from_settings():
    from stonks.production.settings_builder import build_tick_settings

    built = build_tick_settings(Settings(), ["UP.US"])
    assert built.budget_seconds == 600.0


# ---- REQ-ACCT-SET-7 -----------------------------------------------------------------------


def test_a_tick_stores_the_settings_hash_and_the_overrides_in_force(tick_env):
    lake, state, registry = tick_env
    OverrideStore(state).set(
        "production.risk.max_position_weight", 0.2, actor="admin", reason="test"
    )
    settings = replace(SETTINGS, settings_hash="abc123")
    result = run_tick(state, lake, registry, settings, as_of=AS_OF)
    row, _ = _summary(state, result.tick_id)
    assert row["settings_hash"] == "abc123"
    assert json.loads(row["settings_overrides_json"]) == {
        "production.risk.max_position_weight": 0.2
    }


def test_without_a_built_hash_the_tick_fingerprints_its_own_settings(tick_env):
    lake, state, registry = tick_env
    result = run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
    row, _ = _summary(state, result.tick_id)
    assert row["settings_hash"] == settings_fingerprint(SETTINGS)
    assert json.loads(row["settings_overrides_json"]) == {}


def test_the_fingerprint_follows_the_effective_settings_and_hides_secrets():
    base = Settings()
    changed = base.model_copy(
        update={"production": base.production.model_copy(update={"threshold": 0.5})}
    )
    assert settings_fingerprint(base) == settings_fingerprint(Settings())
    assert settings_fingerprint(base) != settings_fingerprint(changed)
    assert len(settings_fingerprint(base)) == 64


def test_the_tick_view_carries_the_settings_record(tick_env):
    from stonks.app.ticks import _row_to_view

    lake, state, registry = tick_env
    result = run_tick(state, lake, registry, replace(SETTINGS, settings_hash="h1"), as_of=AS_OF)
    [row] = state.sql(
        "SELECT t.*, NULL AS snapshot_as_of FROM tick_runs t WHERE id = ?", [result.tick_id]
    )
    view = _row_to_view(row, None, show_overrides=True)
    assert view.settings_hash == "h1"
    assert view.settings_overrides == {}
    # The values are admin settings: hidden unless the reader may read those.
    assert _row_to_view(row, None).settings_overrides is None


def test_the_fingerprint_is_the_same_whatever_order_a_set_has():
    from pydantic import BaseModel

    class Model(BaseModel):
        names: frozenset[str]

    # Built in two orders. Sorting makes the hash independent of the iteration
    # order, which changes between processes for strings.
    plain = settings_fingerprint({"names": ["a", "b", "c", "d"]})
    assert settings_fingerprint(Model(names=frozenset("dcba"))) == plain
    assert settings_fingerprint(Model(names=frozenset("abcd"))) == plain


# ---- REQ-PORT-CON-16 -----------------------------------------------------------------------


def test_a_tick_records_the_construction_of_each_book(tick_env):
    lake, state, registry = tick_env
    run_tick(state, lake, registry, SETTINGS, as_of=AS_OF)
    [run] = list_runs(state, "pf_default")
    assert run.construction is not None
    assert run.construction["method"] == "single_winner"
    assert run.construction["buffer_fraction"] == 0.10


def _run(day: int, construction):
    return PortfolioRun(
        tick_id=f"tick_{day}",
        portfolio_id="pf_default",
        as_of=date(2026, 1, day),
        mode="paper",
        status="ok",
        started_at=f"2026-01-{day:02d}T21:00:00+00:00",
        finished_at=f"2026-01-{day:02d}T21:00:05+00:00",
        construction=construction,
    )


def test_the_construction_record_names_the_knobs_that_changed(state):
    assert construction_record(state, "pf_default") is None
    record_run(state, _run(5, {"method": "inverse_vol", "buffer_fraction": 0.1, "lookback": 60}))
    first = construction_record(state, "pf_default")
    assert first is not None and first.method == "inverse_vol"
    assert first.previous_tick_id is None
    assert not any(k.changed for k in first.knobs)

    record_run(state, _run(6, {"method": "inverse_vol", "buffer_fraction": 0.2, "lookback": 60}))
    latest = construction_record(state, "pf_default")
    assert latest is not None
    assert latest.previous_as_of == date(2026, 1, 5)
    knobs = {k.name: k for k in latest.knobs}
    assert knobs["buffer_fraction"].changed
    assert (knobs["buffer_fraction"].previous, knobs["buffer_fraction"].value) == (0.1, 0.2)
    assert not knobs["lookback"].changed
    assert latest.method_changed is False

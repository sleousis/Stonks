"""How each strategy's figures are labelled (REQ-STRAT-STATE-4, 5 and 7,
REQ-STRAT-INV-8, REQ-UX-DATA-5)."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.app.strategy_figures import FigureReader, load_provenance
from stonks.config import Settings
from stonks.production.golive import required_paper_days
from stonks.production.halts import trip_halt
from stonks.production.pnl import load_pnl
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold

#: Wednesday 11 February 2026, after a normal week.
NOW = datetime(2026, 2, 11, 12, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path) -> Settings:
    out = Settings()
    out.golive.min_days = 5
    out.golive.use_min_trl = False
    out.registry.artifacts_dir = tmp_path / "artifacts"
    return out


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as db:
        db.migrate()
        yield db


@pytest.fixture
def registry(state, settings) -> StrategyRegistry:
    out = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
    out.register(BuyAndHold({"ticker": "UP.US"}), reports=[], strategy_id="bah")
    return out


def _run(state, day: date, status: str = "ok", summary: dict | None = None) -> str:
    tick = f"tick_{day.isoformat()}_{status}"
    state.execute(
        "INSERT INTO tick_runs (id, started_at, finished_at, status, summary_json)"
        " VALUES (?, ?, ?, ?, ?)",
        [tick, f"{day}T21:00:00+00:00", f"{day}T21:05:00+00:00", status, json.dumps(summary or {})],
    )
    return tick


def _book(state, last: date, days: int) -> None:
    for i in range(days):
        day = last - timedelta(days=days - 1 - i)
        tick = _run(state, day)
        state.execute(
            "INSERT INTO shadow_portfolio_snapshots (tick_id, strategy_id, as_of, taken_at,"
            " cash, positions_json, total_value) VALUES (?, 'bah', ?, ?, 0, '{}', ?)",
            [tick, day.isoformat(), f"{day}T21:00:00+00:00", 10_000 + i],
        )


def _read(state, registry, settings, now: datetime = NOW):
    (handle,) = registry.list_all()
    reader = FigureReader(state, settings, now=now)
    return reader.read(handle, registry.get_reports("bah"), load_pnl(state, strategy_id="bah"))


def test_a_result_says_where_it_was_earned_and_when(state, registry, settings):
    _book(state, date(2026, 2, 10), 5)
    got = _read(state, registry, settings)
    assert got.source == "paper"
    assert (got.first_day, got.as_of, got.days) == (date(2026, 2, 6), date(2026, 2, 10), 5)
    assert not got.stale and not got.unavailable


@pytest.mark.parametrize(("days", "early"), [(0, True), (4, True), (5, False)])
def test_too_few_days_on_trial_is_too_early(state, registry, settings, days, early):
    _book(state, date(2026, 2, 10), days)
    got = _read(state, registry, settings)
    assert (got.too_early, got.days, got.min_days) == (early, days, 5)


@pytest.mark.parametrize("status", ["active", "retired"])
@pytest.mark.parametrize(("days", "early"), [(0, False), (4, True), (5, False)])
def test_too_few_days_are_too_early_in_every_status(state, registry, settings, status, days, early):
    """U-06: a Sharpe of 77 after four days is noise, approved or not."""
    registry.set_status("bah", status, actor="t", reason="x" * 30, override=status == "active")
    _book(state, date(2026, 2, 10), days)
    got = _read(state, registry, settings)
    assert (got.too_early, got.days) == (early, days)


def test_the_days_asked_for_are_the_go_live_checks_own(settings):
    assert required_paper_days([], settings.golive) == 5
    settings.golive.use_min_trl = True
    settings.golive.min_days = 63
    assert required_paper_days([], settings.golive) == 63


def test_a_missed_session_makes_the_figures_old(state, registry, settings):
    _book(state, date(2026, 2, 9), 2)  # Monday: Tuesday's run never came
    got = _read(state, registry, settings)
    assert got.stale and got.stale_reason == "no_run"


def test_weekends_and_holidays_do_not_make_figures_old(state, registry, settings):
    _book(state, date(2026, 2, 13), 2)  # Friday, and Monday 16 February is a holiday
    tuesday = datetime(2026, 2, 17, 12, tzinfo=UTC)
    assert not _read(state, registry, settings, tuesday).stale
    wednesday = datetime(2026, 2, 18, 12, tzinfo=UTC)
    assert _read(state, registry, settings, wednesday).stale


def test_a_failed_run_is_named_as_the_reason(state, registry, settings):
    _book(state, date(2026, 2, 9), 2)
    _run(state, date(2026, 2, 10), "error")
    assert _read(state, registry, settings).stale_reason == "run_failed"


def test_a_run_that_could_not_update_this_book_is_named(state, registry, settings):
    _book(state, date(2026, 2, 9), 2)
    outcome = {"strategy_id": "bah", "status": "failed", "error": "boom"}
    _run(state, date(2026, 2, 10), "ok", {"shadow": [outcome]})
    assert _read(state, registry, settings).stale_reason == "book_failed"


def test_a_halt_is_named_as_the_reason(state, registry, settings):
    _book(state, date(2026, 2, 9), 2)
    trip_halt(state, "kill", scope="global", actor="user:ann", reason="a broker problem")
    assert _read(state, registry, settings).stale_reason == "halted"


def test_missing_prices_are_named_as_the_reason(state, registry, settings):
    _book(state, date(2026, 2, 9), 2)
    trip_halt(state, "operational", scope="global", actor="service:health", reason="stale prices")
    assert _read(state, registry, settings).stale_reason == "data_missing"


def test_a_reason_nobody_knows_stays_empty(state, registry, settings):
    _book(state, date(2026, 2, 9), 2)
    _run(state, date(2026, 2, 10), "ok")
    got = _read(state, registry, settings)
    assert got.stale and got.stale_reason is None


def test_a_retired_strategy_keeps_its_record_and_is_never_old(state, registry, settings):
    _book(state, date(2026, 1, 9), 2)
    registry.set_status("bah", "retired", actor="user:ann", reason="not needed any more")
    got = _read(state, registry, settings)
    assert not got.stale and not got.too_early and not got.unavailable


def test_missing_files_make_the_figures_unavailable(state, registry, settings):
    (handle,) = registry.list_all()
    shutil.rmtree(handle.artifact_path)
    got = _read(state, registry, settings)
    assert got.unavailable and "missing" in (got.unavailable_detail or "")


def test_a_class_that_is_gone_makes_the_figures_unavailable(state, registry, settings):
    state.execute("UPDATE strategies SET class_path = 'stonks.gone:Nope'")
    got = _read(state, registry, settings)
    assert got.unavailable and "stonks.gone:Nope" in (got.unavailable_detail or "")


def test_the_lab_run_behind_a_strategy(tmp_path):
    meta = {
        "lab_run_id": "lab_1",
        "n_trials_total": 42,
        "hypothesis": "Winners keep winning.",
        "premortem": "Momentum crashes.",
        "manifest": {"dataset": {"full_window": ["2020-01-02", "2024-12-31"]}},
    }
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    got = load_provenance(tmp_path)
    assert (got.lab_run_id, got.trials) == ("lab_1", 42)
    assert (got.hypothesis, got.premortem) == ("Winners keep winning.", "Momentum crashes.")
    assert (got.tested_from, got.tested_to) == (date(2020, 1, 2), date(2024, 12, 31))


@pytest.mark.parametrize("text", ["", "[]", "not json", '{"manifest": 3, "n_trials_total": true}'])
def test_unreadable_provenance_is_empty(tmp_path, text):
    (tmp_path / "meta.json").write_text(text, encoding="utf-8")
    assert not load_provenance(tmp_path).model_dump(exclude_none=True)
    assert not load_provenance(tmp_path / "nowhere").model_dump(exclude_none=True)

"""Options backtests as lab work: the trial ledger, a manifest that ``stonks
lab verify`` reruns, buy and hold beside the result, cancel and the shared
worker cap (REQ-ADV-OPTBT-9, -10, -11, -12, -14, REQ-ADV-XC-6)."""

from __future__ import annotations

import threading
import time

import pytest

from stonks.app.context import AppContext
from stonks.app.options import OptionsBacktestRequest
from stonks.app.services import Services
from stonks.lab.trials import LAB_RUN_STOPPED_MESSAGE, TrialLedger
from stonks.lab.verify import resolve_target, verify
from stonks.options.reproduce import NO_CHECKS_MESSAGE, OPTIONS_RUN_KIND, options_class_path
from stonks.options.strategies import resolve_option_strategy
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.test_api_options import FIRST, LAST, seed_option_lake

CSP = options_class_path(resolve_option_strategy("cash_secured_put"))


def _request(**extra) -> OptionsBacktestRequest:
    body = {
        "strategy": "cash_secured_put",
        "underlyings": ["UP.US"],
        "start": FIRST,
        "end": LAST,
        "validation": True,
    }
    return OptionsBacktestRequest.model_validate(body | extra)


@pytest.fixture
def make_services(settings, seeded, fake_source):
    seed_option_lake(settings.lake.path)
    made: list[Services] = []

    def make() -> Services:
        svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
        svc.start()
        made.append(svc)
        return svc

    yield make
    for svc in made:
        svc.shutdown()


def _ledger(settings):
    state = SqliteState(settings.state.path)
    return state, TrialLedger(state, settings.registry.artifacts_dir)


def _dsr_trials(view) -> float:
    check = next(v for v in view.validation if v.test_id == "deflated_sharpe")
    return check.metrics["n_trials"]


def test_every_run_is_a_ledger_trial_and_counts_in_the_deflated_sharpe(make_services, settings):
    options = make_services().options
    first = options.run_backtest(_request())
    second = options.run_backtest(_request(validation=False))
    third = options.run_backtest(_request())

    state, ledger = _ledger(settings)
    with state:
        runs = ledger.runs(CSP)
        assert len(runs) == 3
        assert ledger.n_trials(CSP) == 3
        newest = runs[0]
        assert newest["objective"] == "sharpe" and newest["budget"] == 1
        assert newest["verdict"] in ("pass", "fail")
        trials = ledger.trials(newest["id"])
        assert len(trials) == 1 and trials[0].score == pytest.approx(third.sharpe)
        assert trials[0].n_trades == third.fills and trials[0].n_bars == third.days
        assert newest["dataset"]["underlyings"] == ["UP.US"]
        no_checks = next(r for r in runs if r["id"] == runs[1]["id"])
        assert no_checks["verdict"] == "fail" and "not run" in no_checks["error"]
    # Each run counts every run of the strategy so far, itself included (P2).
    assert _dsr_trials(first) == 1
    assert second.verdict == "not_run"
    assert _dsr_trials(third) == 3
    # A caller who ran more trials elsewhere can still raise the count.
    assert _dsr_trials(options.run_backtest(_request(trials=50))) == 50


def test_a_long_run_is_not_closed_by_another_lab_runs_reaper(make_services, settings, monkeypatch):
    """Every lab run start closes ledger runs with no sign of life for a
    lease. A verdict freezes the row, so a long options backtest beats its
    heartbeat or it would end as stopped and lose its result."""
    from stonks.backtest.options_engine import OptionsBacktester

    settings.lab.offload.lease_seconds = 1.0
    real = OptionsBacktester.run
    reaped: list[str] = []

    def slow_run(self):
        time.sleep(2.5)
        state, ledger = _ledger(settings)
        with state:
            reaped.extend(ledger.reap_unfinished(1.0))
        return real(self)

    monkeypatch.setattr(OptionsBacktester, "run", slow_run)
    view = make_services().options.run_backtest(_request(validation=False), started_by="cli")
    assert reaped == [] and view.trials == 1
    state, ledger = _ledger(settings)
    with state:
        run = ledger.runs(CSP)[0]
    assert run["verdict"] == "fail" and run["error"] == NO_CHECKS_MESSAGE
    assert run["started_by"] == "cli"


def test_a_job_names_who_started_the_run(make_services, settings):
    svc = make_services()
    job = svc.options.submit_backtest(_request(validation=False), owner_id="u_trader")
    assert svc.runner.wait(job.id, timeout=60).status == "succeeded"
    state, ledger = _ledger(settings)
    with state:
        run = ledger.runs(CSP)[0]
    assert run["job_id"] == job.id and run["started_by"] == "user:u_trader"


def test_a_run_is_reproduced_from_its_manifest_by_lab_verify(make_services, settings):
    view = make_services().options.run_backtest(_request(validation=False))
    state, ledger = _ledger(settings)
    with state:
        run = ledger.runs(CSP)[0]
        manifest = run["manifest"]
        assert manifest["kind"] == OPTIONS_RUN_KIND
        assert manifest["source_hash"] and "git_sha" in manifest and manifest["config_hash"]
        assert manifest["options"]["strategy"] == "cash_secured_put"
        chains = manifest["chain_fingerprint"]
        assert chains["underlyings"]["UP.US"]["quotes"] > 0 and chains["hash"]
        target = resolve_target(state, None, settings.registry.artifacts_dir, run["id"])

    with DuckDBLake(settings.lake.path) as lake:
        same = verify(target, lake=lake, settings=settings, tolerance=1e-9)
    assert same.error is None, same.error
    assert same.stored_score == pytest.approx(view.sharpe)
    assert same.current_score == pytest.approx(view.sharpe)
    assert same.data_changed is False and not same.moved

    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "UPDATE option_quotes SET bid = bid * 0.5, ask = ask * 0.5"
            " WHERE underlying = 'UP.US' AND as_of = '2026-02-02'"
        )
        changed = verify(target, lake=lake, settings=settings, tolerance=1e-9)
    assert changed.data_changed is True
    assert "option_quotes" in changed.changed_tables
    assert changed.changed_tickers == ["UP.US"]


def test_buy_and_hold_of_the_underlying_is_shown_beside_the_result(make_services):
    view = make_services().options.run_backtest(_request(validation=False))
    bench = view.benchmark
    assert bench is not None and bench.underlyings == ["UP.US"]
    assert bench.currency == view.currency == "USD"
    assert [p.date for p in bench.equity] == [p.date for p in view.equity]
    assert bench.equity[0].value == pytest.approx(100_000.0)
    assert bench.final_return == pytest.approx(bench.equity[-1].value / 100_000.0 - 1)
    assert bench.sharpe is not None and bench.max_drawdown is not None


def test_jobs_wait_for_the_cap_with_a_position_and_cancel_mid_run(
    make_services, settings, monkeypatch
):
    from stonks.backtest import options_engine
    from stonks.core.cancel import checkpoint

    settings.api.max_concurrent_jobs = 1
    started = threading.Event()

    def slow_run(self):
        started.set()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            checkpoint()  # the day loop's cancel point
            time.sleep(0.01)
        raise AssertionError("the cancel never reached the backtest")

    monkeypatch.setattr(options_engine.OptionsBacktester, "run", slow_run)
    svc = make_services()
    running = svc.options.submit_backtest(_request(validation=False))
    assert started.wait(30)
    waiting = svc.options.submit_backtest(_request(validation=False))
    queued = svc.jobs.get(waiting.id)
    assert queued.status == "queued" and queued.queue_position == 1

    assert svc.jobs.cancel(waiting.id).status == "cancelled"
    live = svc.jobs.get(running.id)
    assert live.status == "running" and live.cancellable
    svc.jobs.cancel(running.id)
    assert svc.runner.wait(running.id, timeout=30).status == "cancelled"

    state, ledger = _ledger(settings)
    with state:
        stopped = ledger.runs(CSP)[-1]
        assert stopped["verdict"] == "error" and stopped["error"] == LAB_RUN_STOPPED_MESSAGE
        # A stopped run still counts its one trial (P2).
        assert ledger.n_trials(CSP) == 1

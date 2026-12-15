"""The trial ledger stays fast with a big class (REQ-LAB-PERF-5): the run
list pages its runs (50 by default) and a class with 100,000 trials still
loads its list page and a run page in under 2 seconds."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from stonks.accounts import Role
from stonks.app.trial_ledger import TrialLedgerService
from stonks.auth.principal import ROLE_SCOPES, Principal
from stonks.config import ApiConfig
from stonks.store.state import SqliteState

CLASS = "stonks.strategies.examples.momentum:Momentum"
RUNS = 200
TRIALS_PER_RUN = 500  # 100,000 trials in one class
BUDGET_SECONDS = 2.0


@pytest.fixture(scope="module")
def ledger(tmp_path_factory):
    root = tmp_path_factory.mktemp("ledger")
    path = root / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()
        with s.transaction():
            s.con.executemany(
                "INSERT INTO lab_runs (id, strategy_class, tuner, objective, budget, seed,"
                " dataset_json, started_at, finished_at, verdict)"
                " VALUES (?, ?, 'random', 'sharpe', ?, 1, ?, ?, ?, 'fail')",
                [
                    (
                        f"lab_{i:05d}",
                        CLASS,
                        TRIALS_PER_RUN,
                        json.dumps({"universe": ["AAPL.US"], "full_window": ["2024-01-01"]}),
                        f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00",
                        f"2026-01-01T01:{i // 60:02d}:{i % 60:02d}+00:00",
                    )
                    for i in range(RUNS)
                ],
            )
            s.con.executemany(
                "INSERT INTO lab_trials (run_id, trial_index, params_json, score, n_bars, status)"
                " VALUES (?, ?, ?, ?, 250, 'ok')",
                [
                    (f"lab_{i:05d}", j, json.dumps({"lookback": 5 + j % 200}), 0.001 * j)
                    for i in range(RUNS)
                    for j in range(TRIALS_PER_RUN)
                ],
            )

    @contextmanager
    def state():
        with SqliteState(path) as s:
            yield s

    context = SimpleNamespace(
        state=state, settings=SimpleNamespace(registry=SimpleNamespace(artifacts_dir=root / "art"))
    )
    return TrialLedgerService(context)  # type: ignore[arg-type]


@pytest.fixture
def trader() -> Principal:
    return Principal(
        user_id="usr_t",
        kind="human",
        role=Role.TRADER,
        scopes=frozenset(ROLE_SCOPES[Role.TRADER]),
        mfa_fresh=False,
        via="session",
    )


def _timed(fn):
    started = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - started


def test_the_api_pages_ledger_runs_50_at_a_time_by_default():
    assert ApiConfig().default_page_size == 50


def test_the_run_list_of_a_100000_trial_class_loads_in_under_2_seconds(ledger, trader):
    page, seconds = _timed(lambda: ledger.runs(trader, limit=50, offset=0))
    assert len(page.items) == 50 and page.total == RUNS and page.next_cursor
    assert page.items[0].n_trials_class == RUNS * TRIALS_PER_RUN
    assert seconds < BUDGET_SECONDS, seconds
    nxt, seconds = _timed(
        lambda: ledger.runs(
            trader, strategy_class=CLASS, limit=50, offset=0, cursor=page.next_cursor
        )
    )
    assert len(nxt.items) == 50 and nxt.items[0].id != page.items[0].id
    assert seconds < BUDGET_SECONDS, seconds


def test_a_run_page_of_a_100000_trial_class_loads_in_under_2_seconds(ledger, trader):
    run, seconds = _timed(lambda: ledger.run(trader, "lab_00100"))
    assert len(run.trials) == TRIALS_PER_RUN
    assert run.n_trials_class == RUNS * TRIALS_PER_RUN
    assert seconds < BUDGET_SECONDS, seconds

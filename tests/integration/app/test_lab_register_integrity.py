"""Lab results are honest and immutable.

REQ-LAB-XAREA-1: registering from the lab writes the strategy as ``shadow``
with a ``status_changes`` row whose reason names the run.
REQ-LAB-RUN-16: a registry write that fails after a pass ends the run in
error, registers nothing and keeps the ledger's verdict.
REQ-LAB-RUN-14: a window that ends in the future, or that the lake has no
priced bars for, is refused in words before any job starts.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

import stonks.app.lab as lab_module
from stonks.app.errors import ValidationError
from stonks.app.lab import LabRegisterFailed, LabRunRequest
from stonks.app.strategies import StrategyRef
from stonks.core.protocols import SurvivalReport
from stonks.lab.trials import TrialLedger
from stonks.registry.store import StrategyRegistry


class _PassingTest:
    def __init__(self, test_id: str) -> None:
        self.id = test_id

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(test_id=self.id, passed=True, metrics={})


@pytest.fixture
def passing(monkeypatch):
    monkeypatch.setattr(
        lab_module, "build_survival_test", lambda name, options=None, **_: _PassingTest(name)
    )


def _request(**extra) -> LabRunRequest:
    base = {
        "strategy": StrategyRef(class_path="stonks.strategies.examples.momentum:Momentum"),
        "universe": ["UP.US", "DOWN.US"],
        "start": date(2025, 10, 1),
        "end": date(2026, 4, 1),
        "budget": 1,
        "survival_tests": ["oos"],
        "hypothesis": "Winners keep winning for months",
        "premortem": "Chop",
    }
    base.update(extra)
    return LabRunRequest(**base)


def _strategy_ids(services) -> set[str]:
    with services.context.state() as state:
        return {r["id"] for r in state.sql("SELECT id FROM strategies")}


def _bundles(artifacts) -> set[str]:
    """Strategy bundle folders (``_trials`` holds the ledger's matrices)."""
    return {p.name for p in artifacts.iterdir() if not p.name.startswith("_")}


def _ledger_verdict(services, run_id: str) -> str | None:
    with services.context.state() as state:
        run = TrialLedger(state, services.context.settings.registry.artifacts_dir).run(run_id)
    return None if run is None else run["verdict"]


def test_a_lab_registration_is_logged_with_the_run_id(services, passing):
    view = services.lab.run_lab(_request(register_if_passes=True))
    sid = view.registered_strategy_id
    assert sid is not None
    assert services.strategies.get(sid).status == "shadow"
    (change,) = services.strategies.history(sid)
    assert change.kind == "status"
    assert change.from_status is None and change.to_status == "shadow"
    assert view.run_id in change.reason
    assert change.actor == "lab"


def test_a_failing_registry_write_ends_in_error_and_registers_nothing(
    services, passing, monkeypatch
):
    before = _strategy_ids(services)
    artifacts = services.context.settings.registry.artifacts_dir
    dirs_before = _bundles(artifacts)
    seen: dict[str, str] = {}
    real_log = StrategyRegistry._log

    def broken_log(self, **fields):
        seen["sid"] = fields["strategy_id"]
        real_log(self, **fields)
        raise OSError("disk full")

    monkeypatch.setattr(StrategyRegistry, "_log", broken_log)
    real_run = lab_module.LabRunner.run
    runs: list[str] = []

    def run_and_note(self, *args, **kwargs):
        result = real_run(self, *args, **kwargs)
        runs.append(result.run_id)
        return result

    monkeypatch.setattr(lab_module.LabRunner, "run", run_and_note)

    with pytest.raises(LabRegisterFailed) as caught:
        services.lab.run_lab(_request(register_if_passes=True))

    message = str(caught.value)
    assert "passed" in message and "nothing was registered" in message
    assert "disk full" not in message  # the raw error is for the log
    assert _strategy_ids(services) == before
    assert _bundles(artifacts) == dirs_before
    assert seen["sid"] not in _strategy_ids(services)
    (run_id,) = runs
    assert _ledger_verdict(services, run_id) == "pass"


def test_a_failing_register_hook_also_ends_in_error(services, passing):
    cls = services.strategies.strategy_class(_request().strategy)

    def hook(strategy, reports, **_):
        raise RuntimeError("draft store offline")

    with pytest.raises(LabRegisterFailed):
        services.lab.run_lab_class(cls, _request(register_if_passes=True), register=hook)


def test_a_window_ending_in_the_future_is_refused_in_words(services):
    with pytest.raises(ValidationError, match="in the future"):
        services.lab.submit_lab_run(_request(end=datetime.now(UTC).date() + timedelta(days=30)))


def test_a_window_with_no_priced_bars_is_refused_in_words(services):
    with pytest.raises(ValidationError, match="no priced"):
        services.lab.submit_lab_run(_request(start=date(2001, 1, 1), end=date(2002, 1, 1)))

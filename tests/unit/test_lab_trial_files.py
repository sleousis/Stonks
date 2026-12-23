"""REQ-LAB-LEDG-11: a run's per-trial return file under
``artifacts/_trials/`` that is missing or unreadable makes PBO and data
snooping fail for lack of data, never crash."""

from __future__ import annotations

import pytest

from stonks.lab.survival.base import TuningSetup
from stonks.lab.survival.data_snooping import DataSnoopingTest
from stonks.lab.survival.pbo import PBOTest
from stonks.lab.trials import LabRunContext, LabRunSpec, TrialLedger, TrialRecord
from stonks.store.state import SqliteState


@pytest.fixture
def ledger(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield TrialLedger(state, tmp_path / "artifacts")
    state.close()


def _ctx(ledger: TrialLedger, run_id: str) -> LabRunContext:
    setup = TuningSetup(tuner=None, objective=None, budget=10)  # type: ignore[arg-type]
    trials = [TrialRecord(i, {"x": i}, 0.1 * i) for i in range(10)]
    return LabRunContext(
        setup=setup,
        run_id=run_id,
        ledger=ledger,
        trials=trials,
        trial_matrix=None,
        n_trials_run=10,
        n_trials_class=10,
    )


def _run(ledger: TrialLedger) -> str:
    return ledger.start_run(LabRunSpec(strategy_class="m:C"))


def test_an_unreadable_trial_file_reads_as_no_matrix(ledger):
    run_id = _run(ledger)
    ledger.trials_dir.mkdir(parents=True)
    (ledger.trials_dir / f"{run_id}.npz").write_bytes(b"not a zip file")
    assert ledger.trial_matrix(run_id) is None


@pytest.mark.parametrize("broken", [False, True], ids=["missing", "unreadable"])
@pytest.mark.parametrize("test_cls", [PBOTest, DataSnoopingTest])
def test_pbo_and_data_snooping_fail_for_lack_of_data(ledger, test_cls, broken):
    run_id = _run(ledger)
    if broken:
        ledger.trials_dir.mkdir(parents=True)
        (ledger.trials_dir / f"{run_id}.npz").write_bytes(b"\x00garbage")
    test = test_cls()
    test.bind_run(_ctx(ledger, run_id))
    report = test.run(object(), None)
    assert report.passed is False
    assert report.notes.startswith("insufficient data")


def test_forgetting_a_parked_run_keeps_its_trial_return_file(ledger):
    from stonks.lab.trial_memory import TrialMemory

    run_id = _run(ledger)
    ledger.trials_dir.mkdir(parents=True)
    kept = ledger.trials_dir / f"{run_id}.npz"
    kept.write_bytes(b"x")
    TrialMemory.forget(ledger.trials_dir, run_id)
    assert kept.exists()

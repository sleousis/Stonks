"""REQ-LAB-LEDG-11: ``stonks backup`` keeps the per-trial return files under
``artifacts/_trials/`` and a restore brings them back readable."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

from stonks.lab.trials import LabRunSpec, TrialLedger, TrialMatrix, TrialRecord
from stonks.ops.backup import DataPaths, create_backup, verify_backup
from stonks.ops.restore import restore_backup
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _paths(root):
    return DataPaths(
        lake=root / "lake.duckdb", state=root / "state.sqlite", artifacts=root / "artifacts"
    )


def test_backup_and_restore_keep_the_trial_return_files(tmp_path):
    src = _paths(tmp_path / "data")
    with DuckDBLake(src.lake) as lake:
        lake.migrate()
    matrix = TrialMatrix(
        index=pd.date_range("2024-01-01", periods=5, freq="D").values,
        values=np.arange(10, dtype=float).reshape(5, 2),
    )
    with SqliteState(src.state) as state:
        state.migrate()
        ledger = TrialLedger(state, src.artifacts)
        run_id = ledger.start_run(LabRunSpec(strategy_class="m:C"))
        ledger.record_trials(run_id, [TrialRecord(0, {}, 0.1), TrialRecord(1, {}, 0.2)], matrix)

    backup = create_backup(src, tmp_path / "backups")
    manifest = json.loads((backup / "manifest.json").read_text())
    assert any(f["path"] == f"artifacts/_trials/{run_id}.npz" for f in manifest["files"])
    assert verify_backup(backup).ok

    dst = _paths(tmp_path / "restored")
    restore_backup(backup, dst)
    with SqliteState(dst.state) as state:
        restored = TrialLedger(state, dst.artifacts).trial_matrix(run_id)
    assert restored is not None
    assert np.array_equal(restored.values, matrix.values)

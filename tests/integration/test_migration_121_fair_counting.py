"""Migration 121: a draft from before fair counting gets a lineage with its
earlier tests and the last day they saw (REQ-FLOW-MIG-5)."""

from __future__ import annotations

import json
from datetime import date

from stonks.lab.lineage import LineageStore
from stonks.store import state as state_module
from stonks.store.state import SqliteState


def test_drafts_from_before_keep_their_checks_and_what_they_saw(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite"
    real = state_module.migration_files
    monkeypatch.setattr(
        state_module, "migration_files", lambda d: [f for f in real(d) if f[0] < 121]
    )
    with SqliteState(path) as state:
        state.migrate()
        for draft, kind in (("d1", "rule"), ("d2", "rule"), ("d3", "code")):
            state.execute(
                "INSERT INTO strategy_drafts (id, name, kind, created_at, updated_at)"
                " VALUES (?, 'n', ?, '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00')",
                [draft, kind],
            )
        jobs = [
            ("j1", "backtest", {"end": "2026-12-01"}, "succeeded"),
            ("j2", "studio_lab_run", {"request": {"end": "2025-11-30"}}, "succeeded"),
            ("j3", "backtest", {"end": "2026-12-09"}, "failed"),
        ]
        for job, kind, params, status in jobs:
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, created_at)"
                " VALUES (?, ?, ?, ?, '2026-12-01T00:00:00+00:00')",
                [job, kind, json.dumps(params), status],
            )
        runs = [("j1", "d1"), ("j2", "d1"), ("j3", "d1"), ("gone", "d2")]
        for job, draft in runs:
            state.execute(
                "INSERT INTO draft_runs (job_id, draft_id, kind, created_at)"
                " VALUES (?, ?, ?, '2026-11-20T10:00:00+00:00')",
                [job, draft, "lab_run" if job == "j2" else "backtest"],
            )
    monkeypatch.setattr(state_module, "migration_files", real)
    with SqliteState(path) as state:
        state.migrate()
        store = LineageStore(state)
        drafts = {r["id"]: r["lineage_id"] for r in state.sql("SELECT * FROM strategy_drafts")}
        assert drafts["d3"] is None
        seen = {d: store.get(drafts[d]) for d in ("d1", "d2")}
        # a failed run showed nothing, and a run whose job is gone may have
        # read up to the day it ran
        assert [store.n_looks(seen[d].id) for d in ("d1", "d2")] == [2, 1]
        assert seen["d1"].seen_until == date(2026, 12, 1)
        assert seen["d2"].seen_until == date(2026, 11, 20)
        assert {x.practice_end for x in seen.values()} == {None}  # fixed at the first use

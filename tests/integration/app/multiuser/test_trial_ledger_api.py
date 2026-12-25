"""The trial ledger read back (roadmap 18.7, BL-04): recorded lab runs with
their hypothesis and trials, for anyone who may run the lab."""

from __future__ import annotations

import math

from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.store.state import SqliteState

CLASS = "stonks.strategies.examples.momentum:Momentum"


def _record(settings, hypothesis: str, scores: list[float], verdict="fail", started_by=None) -> str:
    with SqliteState(settings.state.path) as state:
        ledger = TrialLedger(state, settings.registry.artifacts_dir)
        spec = LabRunSpec(
            strategy_class=CLASS,
            hypothesis=hypothesis,
            premortem="it stops working when trends vanish",
            tuner="random",
            objective="sharpe",
            budget=len(scores),
            seed=0,
            dataset={
                "universe": ["UP.US", "DOWN.US"],
                "full_window": ["2025-10-01", "2026-04-01"],
                "interval": "1d",
                "universe_id": "mine",
            },
            started_by=started_by,
        )
        trials = [
            TrialRecord(trial_index=i, params={"lookback_days": 5 + i}, score=s)
            for i, s in enumerate(scores)
        ]
        return ledger.record_run(spec, trials, verdict=verdict)


def test_the_ledger_lists_runs_newest_first_with_trial_counts(client, settings, people):
    first = _record(settings, "trend persists", [0.4, math.nan])
    second = _record(settings, "trend persists again", [1.2], verdict="pass")
    alice = people["alice"]["headers"]
    page = client.get("/api/lab/ledger", headers=alice)
    assert page.status_code == 200, page.text
    body = page.json()
    assert [r["id"] for r in body["items"]] == [second, first] and body["total"] == 2
    old = body["items"][1]
    assert (old["n_trials"], old["n_failed"], old["best_score"]) == (2, 1, 0.4)
    assert old["hypothesis"] == "trend persists" and old["verdict"] == "fail"
    assert (old["universe_id"], old["tickers"], old["start"], old["end"]) == (
        "mine",
        2,
        "2025-10-01",
        "2026-04-01",
    )
    filtered = client.get("/api/lab/ledger", params={"strategy_class": "x:Y"}, headers=alice)
    assert filtered.json()["total"] == 0


def test_one_run_shows_every_trial_and_the_class_count(client, settings, people):
    run_id = _record(settings, "trend persists", [0.4, math.nan])
    _record(settings, "another try", [0.1])
    detail = client.get(f"/api/lab/ledger/{run_id}", headers=people["bob"]["headers"])
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert [(t["trial_index"], t["score"], t["status"]) for t in body["trials"]] == [
        (0, 0.4, "ok"),
        (1, None, "failed"),
    ]
    assert body["n_trials_class"] == 3
    # the trials view's frame: the objective, the spec, tuned and fixed
    assert body["objective_label"] == "Sharpe"
    assert "lookback_days" in body["tuned"]
    assert body["parameters"][0]["name"] == "lookback_days"
    assert body["trials"][0]["n_trades"] is None  # recorded without a count
    missing = client.get("/api/lab/ledger/lab_missing", headers=people["bob"]["headers"])
    assert missing.status_code == 404


def test_a_run_says_its_robustness_apart_from_how_its_trials_ran(client, settings, people):
    """Visual audit M5: a run whose trials all ran but whose strategy did not
    survive the robustness tests reads "did not survive", with every trial
    "ran", never a "failed" run over "passed" trials."""
    run_id = _record(settings, "trend persists", [0.4, 0.5, math.nan])
    passed = _record(settings, "it holds", [1.2], verdict="pass")
    errored = _record(settings, "it broke", [math.nan], verdict="error")
    alice = people["alice"]["headers"]
    rows = {r["id"]: r for r in client.get("/api/lab/ledger", headers=alice).json()["items"]}
    assert rows[run_id]["robustness"] == "did_not_survive"
    assert (rows[run_id]["trials_ran"], rows[run_id]["trials_errored"]) == (2, 1)
    assert rows[passed]["robustness"] == "survived"
    assert rows[errored]["robustness"] == "error"
    detail = client.get(f"/api/lab/ledger/{run_id}", headers=alice).json()
    assert [t["outcome"] for t in detail["trials"]] == ["ran", "ran", "error"]


def test_a_failed_runs_raw_error_is_for_admins_only(client, settings, people):
    """Everyone reads why a run failed in plain words, only admins read the
    raw error, in the list and on the run, like a crashed job."""
    run_id = _record(settings, "it broke", [math.nan], verdict=None)
    with SqliteState(settings.state.path) as state:
        TrialLedger(state, settings.registry.artifacts_dir).finish_run(
            run_id,
            "error",
            error="The run stopped because of a problem on our side.",
            error_detail="TypeError: cannot pickle '_thread.lock' object",
        )
    for who, detail in (("alice", None), ("ada", "TypeError: cannot pickle '_thread.lock' object")):
        headers = people[who]["headers"]
        listed = client.get("/api/lab/ledger", headers=headers).json()["items"]
        (row,) = [r for r in listed if r["id"] == run_id]
        one = client.get(f"/api/lab/ledger/{run_id}", headers=headers).json()
        for body in (row, one):
            assert body["error"] == "The run stopped because of a problem on our side."
            assert body["error_detail"] == detail, who


def test_viewers_cannot_read_the_ledger(client, people):
    assert client.get("/api/lab/ledger", headers=people["vic"]["headers"]).status_code == 403


def test_only_admins_see_who_started_each_run(client, settings, people):
    """REQ-LAB-ROLE-8: an admin reads who or what started each ledger run,
    with the person's name for a run a person started, so misuse of shared
    compute can be traced. Traders never see it (REQ-LAB-ROLE-6)."""
    bob = people["bob"]["id"]
    by_bob = _record(settings, "bob's idea", [0.4], started_by=f"user:{bob}")
    by_cli = _record(settings, "a shell run", [0.2], started_by="cli")
    unknown = _record(settings, "an old run", [0.1])
    for who, expect in (
        ("alice", {by_bob: (None, None), by_cli: (None, None), unknown: (None, None)}),
        (
            "ada",
            {
                by_bob: (f"user:{bob}", "bob (bob@example.com)"),
                by_cli: ("cli", None),
                unknown: (None, None),
            },
        ),
    ):
        headers = people[who]["headers"]
        listed = client.get("/api/lab/ledger", headers=headers).json()["items"]
        got = {r["id"]: (r["started_by"], r["started_by_name"]) for r in listed}
        assert got == expect, who
        one = client.get(f"/api/lab/ledger/{by_bob}", headers=headers).json()
        assert (one["started_by"], one["started_by_name"]) == expect[by_bob], who

"""Roadmap 22.6: scheduled retraining adds candidate versions, never swaps."""

from __future__ import annotations

import json
import time
from datetime import date, timedelta

import pandas as pd
import pytest

from stonks.lifecycle.locks import claim_retrains
from stonks.lifecycle.retrain import FIT_FAILED_MESSAGE, retrain_models
from stonks.lifecycle.settings import ModelLifecycleSettings
from stonks.registry.store import StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status
from tests.fixtures.lifecycle import FailingFit, HangingFit, MeanFit, ReferenceFit

AS_OF = date(2026, 3, 20)
SETTINGS = ModelLifecycleSettings(lookback_days=60)


@pytest.fixture
def env(tmp_path, lake_trending):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    yield lake_trending, state, registry
    state.close()


def _run(env, **kwargs):
    lake, state, registry = env
    kwargs.setdefault("universe", ["UP.US"])
    return retrain_models(
        state, lake, registry, SETTINGS, as_of=AS_OF, actor="test", max_workers=1, **kwargs
    )


def test_retrain_adds_a_candidate_and_keeps_the_live_model(env):
    _, _, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    plain = registry.register(BuyAndHold({"ticker": "UP.US"}), reports=[])

    summary = _run(env)

    assert [(o.strategy_id, o.status, o.version) for o in summary.outcomes] == [
        (sid, "candidate", 2)
    ]
    versions = ModelVersionRegistry.on(registry)
    assert {v.version: v.status for v in versions.list(sid)} == {1: "live", 2: "candidate"}
    candidate = versions.get(sid, 2)
    # the fit's own last day: the day before as_of
    assert candidate.train_end == AS_OF - timedelta(days=1)
    assert candidate.fit["train_window"][1] == "2026-03-19"
    assert candidate.fit["train_window"][0] == "2026-01-19"
    assert candidate.artifact_path.is_dir()
    fitted = versions.load(sid, 2)
    assert isinstance(fitted, MeanFit) and fitted.mean_close is not None
    # the live model is untouched: the registered, unfitted one
    assert registry.load(sid).mean_close is None  # type: ignore[attr-defined]
    assert versions.list(plain)[0].status == "live"


def test_same_day_rerun_is_a_no_op_unless_forced(env):
    _, _, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    _run(env)
    again = _run(env)
    assert [(o.status, o.detail) for o in again.outcomes] == [
        ("skipped", "fitted up to 2026-03-19 already")
    ]
    forced = _run(env, force=True)
    assert [(o.status, o.version) for o in forced.outcomes] == [("candidate", 3)]
    statuses = {v.version: v.status for v in ModelVersionRegistry.on(registry).list(sid)}
    assert statuses == {1: "live", 2: "rejected", 3: "candidate"}


def test_failed_fit_is_recorded_and_others_still_fit(env):
    _, _, registry = env
    bad = registry.register(FailingFit({"ticker": "UP.US"}), reports=[])
    good = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    summary = _run(env)
    by_sid = {o.strategy_id: o for o in summary.outcomes}
    assert by_sid[bad].status == "failed"
    assert by_sid[bad].detail == FIT_FAILED_MESSAGE  # the raw error is for admins
    assert by_sid[good].status == "candidate"
    versions = ModelVersionRegistry.on(registry)
    assert versions.get(bad, 2).status == "failed"
    assert versions.get(bad, 2).error == FIT_FAILED_MESSAGE
    assert "too few trades" in (versions.get(bad, 2).error_detail or "")
    assert not versions.get(bad, 2).artifact_path.exists()


def test_named_strategies_and_statuses(env):
    _, _, registry = env
    retired = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    seed_status(registry, retired, "retired")
    plain = registry.register(BuyAndHold({"ticker": "UP.US"}), reports=[])
    assert _run(env).outcomes == []
    named = _run(env, strategy_ids=[plain, retired])
    assert [(o.strategy_id, o.status, o.detail) for o in named.outcomes] == [
        (plain, "skipped", "strategy does not learn from data"),
        (retired, "skipped", "strategy is retired"),
    ]
    with pytest.raises(KeyError):
        _run(env, strategy_ids=["nope"])


def test_parallel_fits_match_serial(env):
    lake, state, registry = env
    a = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    b = registry.register(MeanFit({"ticker": "DOWN.US"}), reports=[])
    summary = retrain_models(
        state, lake, registry, SETTINGS, as_of=AS_OF, universe=["UP.US", "DOWN.US"],
        actor="test", max_workers=2,
    )  # fmt: skip
    assert [o.status for o in summary.outcomes] == ["candidate", "candidate"]
    versions = ModelVersionRegistry.on(registry)
    means = {sid: versions.get(sid, 2).fit["mean_close"] for sid in (a, b)}
    assert means[a] > 150 > means[b]


def test_a_stored_universe_is_resolved_over_the_new_window(env):
    lake, _, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    handle = next(h for h in registry.list_all() if h.id == sid)
    meta_path = handle.artifact_path / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["manifest"] = {"dataset": {"universe": ["DOWN.US"], "universe_id": "u_live"}}
    meta_path.write_text(json.dumps(meta))
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {
                    "universe_id": "u_live",
                    "ticker": "DOWN.US",
                    "start_date": date(2020, 1, 1),
                    "end_date": date(2025, 6, 1),
                },
                {
                    "universe_id": "u_live",
                    "ticker": "UP.US",
                    "start_date": date(2025, 6, 1),
                    "end_date": None,
                },
            ]
        )
    )
    summary = _run(env, universe=[])
    assert [o.status for o in summary.outcomes] == ["candidate"]
    version = ModelVersionRegistry.on(registry).get(sid, 2)
    stored = json.loads((version.artifact_path / "meta.json").read_text())
    assert stored["universe"] == ["UP.US"] and stored["universe_id"] == "u_live"


# ---- bounded, one at a time, on complete data (P49) ------------------------------


def test_a_fit_past_its_limit_is_stopped_and_recorded_as_timed_out(env, monkeypatch):
    """REQ-STRAT-MODEL-17."""
    lake, state, registry = env
    stuck = registry.register(HangingFit({"ticker": "UP.US"}), reports=[])
    good = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    monkeypatch.setattr("stonks.lifecycle.retrain._KILL_GRACE_SECONDS", 0.0)
    began = time.monotonic()
    summary = retrain_models(
        state, lake, registry, SETTINGS.model_copy(update={"fit_timeout_seconds": 3.0}),
        as_of=AS_OF, universe=["UP.US"], actor="test", max_workers=2,
    )  # fmt: skip
    assert time.monotonic() - began < 120
    by_sid = {o.strategy_id: o for o in summary.outcomes}
    assert by_sid[good].status == "candidate"
    assert by_sid[stuck].status == "failed"
    version = ModelVersionRegistry.on(registry).get(stuck, 2)
    assert version.status == "failed"
    assert "timed out" in (version.error or "") and "3 seconds" in (version.error or "")


def test_the_default_fit_limit_is_thirty_minutes():
    assert ModelLifecycleSettings().fit_timeout_seconds == 30 * 60


def test_a_strategy_already_being_retrained_is_left_alone(env):
    """REQ-STRAT-LIM-5."""
    _, state, registry = env
    busy = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    free = registry.register(MeanFit({"ticker": "DOWN.US"}), reports=[])
    with claim_retrains(str(state._path), [busy]) as mine:
        assert mine == {busy}
        summary = _run(env, universe=["UP.US", "DOWN.US"])
    by_sid = {o.strategy_id: o for o in summary.outcomes}
    assert (by_sid[busy].status, by_sid[busy].detail) == ("skipped", "already being retrained")
    assert by_sid[free].status == "candidate"
    # released: the next one runs
    again = _run(env, strategy_ids=[busy])
    assert [o.status for o in again.outcomes] == ["candidate"]


def test_missing_data_fails_the_version_with_the_preflight_message(env):
    """REQ-STRAT-XA-8."""
    lake, state, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    summary = _run(env, universe=["UP.US", "GONE.US"])
    (outcome,) = summary.outcomes
    assert outcome.status == "failed"
    assert "[missing_data] 1 of 2 tickers have no 1d bars" in (outcome.detail or "")
    version = ModelVersionRegistry.on(registry).get(sid, 2)
    assert "GONE.US" in (version.error or "")

    # an admin may allow a share, and the version then names what it lacked
    allowed = retrain_models(
        state, lake, registry, SETTINGS.model_copy(update={"max_missing_share": 0.5}),
        as_of=AS_OF, universe=["UP.US", "GONE.US"], actor="test", max_workers=1,
    )  # fmt: skip
    assert [o.status for o in allowed.outcomes] == ["candidate"]
    stored = ModelVersionRegistry.on(registry).get(sid, 3)
    meta = json.loads((stored.artifact_path / "meta.json").read_text())
    codes = {i["code"]: i for i in meta["preflight"]["issues"]}
    assert codes["missing_data"]["details"]["tickers"] == ["GONE.US"]


def test_no_data_and_missing_references_fail_the_version(env):
    _, _, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    (empty,) = _run(env, universe=["GONE.US"]).outcomes
    assert empty.status == "failed" and "[no_data]" in (empty.detail or "")
    ref = registry.register(ReferenceFit({"ticker": "UP.US"}), reports=[])
    (blind,) = _run(env, strategy_ids=[ref]).outcomes
    assert blind.status == "failed" and "[missing_reference_data]" in (blind.detail or "")
    assert "REF.US" in (blind.detail or "")
    assert ModelVersionRegistry.on(registry).get(sid, 1).status == "live"


def test_a_candidate_on_trial_is_not_replaced_by_the_weekly_retrain(env, monkeypatch):
    """REQ-STRAT-MODEL-7: a weekly fit must not throw away a candidate before
    its test book has had the swap check's ``min_days``."""
    import stonks.lifecycle.retrain as retrain_mod

    lake, state, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    _run(env)
    book_days = {"n": 5}
    monkeypatch.setattr(retrain_mod, "trial_days", lambda _state, _sid, _version: book_days["n"])

    def weekly(weeks: int):
        return retrain_models(
            state, lake, registry, SETTINGS, as_of=AS_OF + timedelta(days=7 * weeks),
            universe=["UP.US"], actor="test", max_workers=1,
        )  # fmt: skip

    (outcome,) = weekly(1).outcomes
    assert outcome.status == "skipped"
    assert outcome.detail == "candidate v2 is on trial: 5 of 20 test book days"
    versions = ModelVersionRegistry.on(registry)
    assert versions.get(sid, 2).status == "candidate"

    # once the trial has its days the next fit may replace it
    book_days["n"] = 20
    (after,) = weekly(2).outcomes
    assert (after.status, after.version) == ("candidate", 3)
    assert versions.get(sid, 2).status == "rejected"


def test_a_stuck_trial_does_not_block_retraining_forever(env, monkeypatch):
    """P49: a candidate whose book never fills is refit after max_trial_days."""
    import stonks.lifecycle.retrain as retrain_mod

    lake, state, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    _run(env)
    monkeypatch.setattr(retrain_mod, "trial_days", lambda *_: 0)
    short = SETTINGS.model_copy(update={"max_trial_days": 7})
    summary = retrain_models(
        state, lake, registry, short, as_of=AS_OF + timedelta(days=6), universe=["UP.US"],
        actor="test", max_workers=1,
    )  # fmt: skip
    assert [o.status for o in summary.outcomes] == ["skipped"]
    summary = retrain_models(
        state, lake, registry, short, as_of=AS_OF + timedelta(days=8), universe=["UP.US"],
        actor="test", max_workers=1,
    )  # fmt: skip
    assert [(o.status, o.version) for o in summary.outcomes] == [("candidate", 3)]
    assert ModelVersionRegistry.on(registry).get(sid, 2).status == "rejected"


def test_the_default_trial_bound_is_ninety_days():
    assert ModelLifecycleSettings().max_trial_days == 90


# ---- REQ-STRAT-MODEL-16: the data and code of each fit ------------------------------


def test_a_candidate_records_the_data_fingerprint_and_code_of_its_fit(env):
    from stonks.core.interval import Interval
    from stonks.lab.dataset import LabDataset
    from stonks.lab.manifest import data_fingerprint

    lake, _, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    _run(env)
    candidate = ModelVersionRegistry.on(registry).get(sid, 2)
    lineage = candidate.lineage
    assert lineage is not None
    assert lineage["data_window"] == ["2026-01-19", "2026-03-20"]
    assert lineage["interval"] == "1d" and lineage["tickers"] == 1
    expected = data_fingerprint(
        LabDataset(
            lake=lake,
            universe=["UP.US"],
            start=date(2026, 1, 19),
            end=AS_OF,
            interval=Interval.DAY_1,
            train_end=AS_OF - timedelta(days=1),
        )
    )
    assert lineage["data_hash"] == expected["hash"]
    assert lineage["stonks_version"] and lineage["source_hash"]
    assert "git_sha" in lineage
    # The full fingerprint sits beside the model, so `lab verify` style checks
    # can recompute it.
    meta = json.loads((candidate.artifact_path / "meta.json").read_text())
    assert meta["lineage"]["data_fingerprint"]["hash"] == expected["hash"]


def test_a_swapped_in_version_keeps_its_stored_universe_for_the_next_retrain(env):
    """After a swap the strategy points at a version bundle, whose meta.json
    names the universe at its top level, not under a lab manifest."""
    lake, _, registry = env
    sid = registry.register(MeanFit({"ticker": "UP.US"}), reports=[])
    handle = next(h for h in registry.list_all() if h.id == sid)
    meta_path = handle.artifact_path / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["manifest"] = {"dataset": {"universe": ["UP.US"], "universe_id": "u_live"}}
    meta_path.write_text(json.dumps(meta))
    lake.upsert_universe_membership(
        pd.DataFrame(
            [{"universe_id": "u_live", "ticker": "UP.US", "start_date": date(2020, 1, 1),
              "end_date": None}]
        )
    )  # fmt: skip
    _run(env, universe=[])
    versions = ModelVersionRegistry.on(registry)
    versions.swap(sid, 2, actor="test", override=True, reason="x" * 30)
    summary = _run(env, universe=[], force=True)
    assert [o.status for o in summary.outcomes] == ["candidate"]
    stored = json.loads((versions.get(sid, 3).artifact_path / "meta.json").read_text())
    assert stored["universe_id"] == "u_live"

"""REQ-STRAT-MODEL-16 (each version records the data and code of its fit)
and REQ-STRAT-MODEL-19 (an admin rolls back to the previous archived
version through the same logged swap)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.registry.lineage import lineage_from_manifest
from stonks.registry.store import GovernanceError, StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from tests.fixtures.governance import seed_status

LONG_REASON = "the new fit trades badly since the swap, back to the old one"

MANIFEST = {
    "git_sha": "a" * 40,
    "git_dirty": False,
    "source_hash": "s" * 64,
    "stonks_version": "1.2.3",
    "libraries": {"pandas": "2.2", "uv.lock": "l" * 64},
    "data_fingerprint": {
        "window": ["2023-01-01", "2024-12-31"],
        "interval": "1d",
        "tickers": {"A.US": {}, "B.US": {}},
        "hash": "d" * 64,
    },
}


@pytest.fixture
def env(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    reg = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    sid = reg.register(BuyAndHold({"ticker": "A.US"}), reports=[])
    versions = ModelVersionRegistry.on(reg)
    yield reg, versions, state, sid
    state.close()


def _candidate(versions: ModelVersionRegistry, sid: str, *, lineage=None) -> int:
    version, rel, folder = versions.next_version(sid)
    BuyAndHold({"ticker": "A.US", "allocation": 0.5}).save(folder)
    versions.add_candidate(
        sid,
        version,
        rel,
        train_start=date(2024, 1, 1),
        train_end=date(2025, 1, 1),
        fit={"n": 3},
        actor="test",
        lineage=lineage,
    )
    return version


def _swap(versions: ModelVersionRegistry, sid: str, version: int) -> None:
    versions.swap(sid, version, actor="cli", override=True, reason=LONG_REASON)


# ---- REQ-STRAT-MODEL-16 -------------------------------------------------------------


def test_lineage_keeps_the_data_hash_and_code_identity_of_a_manifest():
    lineage = lineage_from_manifest(MANIFEST)
    assert lineage == {
        "data_hash": "d" * 64,
        "data_window": ["2023-01-01", "2024-12-31"],
        "interval": "1d",
        "tickers": 2,
        "git_sha": "a" * 40,
        "git_dirty": False,
        "source_hash": "s" * 64,
        "stonks_version": "1.2.3",
        "uv_lock": "l" * 64,
    }
    assert lineage_from_manifest({}) is None
    assert lineage_from_manifest(None) is None


def test_a_candidate_stores_its_lineage(env):
    _, versions, _, sid = env
    lineage = lineage_from_manifest(MANIFEST)
    v2 = _candidate(versions, sid, lineage=lineage)
    assert versions.get(sid, v2).lineage == lineage


def test_the_baseline_takes_its_lineage_from_the_lab_manifest(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    try:
        reg = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
        sid = reg.register(BuyAndHold({"ticker": "A.US"}), reports=[], meta={"manifest": MANIFEST})
        reg_versions = ModelVersionRegistry.on(reg)
        (v1,) = reg_versions.list(sid)
        assert v1.lineage is not None and v1.lineage["data_hash"] == "d" * 64
        assert v1.lineage["git_sha"] == "a" * 40
    finally:
        state.close()


def test_a_baseline_without_a_manifest_has_no_lineage(env):
    _, versions, _, sid = env
    assert versions.live(sid).lineage is None


# ---- REQ-STRAT-MODEL-19 -------------------------------------------------------------


def test_rollback_makes_the_previous_archived_version_live_again(env):
    reg, versions, _, sid = env
    v2 = _candidate(versions, sid)
    _swap(versions, sid, v2)
    event = versions.rollback(sid, 1, actor="user:admin", reason=LONG_REASON)
    assert (event.kind, event.from_status, event.to_status) == ("swap", "archived", "live")
    assert event.reason == f"rollback: {LONG_REASON}"
    statuses = {v.version: v.status for v in versions.list(sid)}
    assert statuses == {1: "live", v2: "archived"}
    handle = next(h for h in reg.list_all() if h.id == sid)
    assert handle.artifact_path == versions.get(sid, 1).artifact_path
    last_two = versions.history(sid)[-2:]
    assert [(e.version, e.from_status, e.to_status) for e in last_two] == [
        (v2, "live", "archived"),
        (1, "archived", "live"),
    ]
    assert last_two[0].reason == f"rolled back to v1: {LONG_REASON}"


def test_rollback_is_only_to_the_version_the_last_swap_archived(env):
    _, versions, _, sid = env
    v2 = _candidate(versions, sid)
    _swap(versions, sid, v2)
    v3 = _candidate(versions, sid)
    _swap(versions, sid, v3)
    with pytest.raises(GovernanceError, match=f"only to v{v2}"):
        versions.rollback(sid, 1, actor="cli", reason=LONG_REASON)
    with pytest.raises(GovernanceError, match="archived"):
        versions.rollback(sid, v3, actor="cli", reason=LONG_REASON)
    versions.rollback(sid, v2, actor="cli", reason=LONG_REASON)
    assert versions.live(sid).version == v2
    # A second rollback goes back to the version the rollback archived.
    with pytest.raises(GovernanceError, match=f"only to v{v3}"):
        versions.rollback(sid, 1, actor="cli", reason=LONG_REASON)


def test_rollback_needs_a_long_reason_and_a_strategy_that_is_not_retired(env):
    reg, versions, _, sid = env
    with pytest.raises(GovernanceError, match="no archived version"):
        versions.rollback(sid, 1, actor="cli", reason=LONG_REASON)
    v2 = _candidate(versions, sid)
    _swap(versions, sid, v2)
    with pytest.raises(GovernanceError, match="at least"):
        versions.rollback(sid, 1, actor="cli", reason="short")
    seed_status(reg, sid, "retired")
    with pytest.raises(GovernanceError, match="retired"):
        versions.rollback(sid, 1, actor="cli", reason=LONG_REASON)
    assert versions.live(sid).version == v2


def test_rollback_waits_for_a_running_tick(env):
    from stonks.production.tick_lock import tick_lock
    from stonks.registry.versions import SwapBusy

    _, versions, state, sid = env
    v2 = _candidate(versions, sid)
    _swap(versions, sid, v2)
    with tick_lock(state), pytest.raises(SwapBusy):
        versions.rollback(sid, 1, actor="cli", reason=LONG_REASON)
    assert versions.live(sid).version == v2

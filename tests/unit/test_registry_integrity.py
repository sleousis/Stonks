"""REQ-STRAT-REG-18: a bundle that changed since it was stored is refused."""

from __future__ import annotations

import json
import shutil
from datetime import date

import pytest

from stonks.app.errors import ConflictError
from stonks.registry.artifact import update_meta
from stonks.registry.integrity import bundle_sha256
from stonks.registry.store import ArtifactChangedError, StrategyRegistry
from stonks.registry.versions import ModelVersionRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.momentum import Momentum


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


@pytest.fixture
def registry(state, tmp_path):
    return StrategyRegistry(state, tmp_path / "artifacts")


def _tamper(folder, lookback: int = 99) -> None:
    path = folder / "params.json"
    params = json.loads(path.read_text())
    params["lookback_days"] = lookback
    path.write_text(json.dumps(params))


def test_register_stores_the_hash_and_an_untouched_bundle_loads(state, registry, tmp_path):
    sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
    (row,) = state.sql("SELECT artifact_sha256 FROM strategies WHERE id = ?", [sid])
    assert row["artifact_sha256"] == bundle_sha256(tmp_path / "artifacts" / sid)
    assert registry.load(sid).params["lookback_days"] == 20


def test_a_changed_added_or_missing_file_is_refused_with_a_plain_message(registry, tmp_path):
    sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
    folder = tmp_path / "artifacts" / sid
    original = (folder / "params.json").read_bytes()

    _tamper(folder)
    with pytest.raises(ArtifactChangedError) as err:
        registry.load(sid)
    text = str(err.value)
    assert sid in text
    assert "changed since they were stored" in text
    assert "backup" in text
    assert str(tmp_path) not in text  # no paths of this machine

    (folder / "params.json").write_bytes(original)
    assert registry.load(sid).params["lookback_days"] == 20
    (folder / "model.joblib").write_bytes(b"planted")
    with pytest.raises(ArtifactChangedError):
        registry.load(sid)
    shutil.rmtree(folder)
    with pytest.raises(ArtifactChangedError):
        registry.load(sid)


def test_lab_provenance_and_later_versions_do_not_change_the_hash(registry, tmp_path):
    """``meta.json`` is never read by a load and gains lab provenance after
    the registration. Each version under ``versions/`` has its own hash."""
    sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
    folder = tmp_path / "artifacts" / sid
    update_meta(folder, {"lab_run_id": "run_1"})
    (folder / "versions" / "v2").mkdir(parents=True)
    (folder / "versions" / "v2" / "params.json").write_text("{}")
    assert registry.load(sid).params["lookback_days"] == 20


def _candidate(registry, versions, sid: str, lookback: int):
    version, rel, folder = versions.next_version(sid)
    folder.mkdir(parents=True)
    Momentum({"lookback_days": lookback}).save(folder)
    versions.add_candidate(
        sid, version, rel, train_start=date(2026, 1, 1), train_end=date(2026, 6, 1), actor="user:a"
    )
    return version, folder


def test_a_candidate_carries_its_own_hash_into_the_swap(registry, tmp_path):
    sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
    versions = ModelVersionRegistry.on(registry)
    version, folder = _candidate(registry, versions, sid, 40)
    assert versions.load(sid, version).params["lookback_days"] == 40
    versions.swap(
        sid, version, actor="user:a", override=True, reason="the refit handles the new regime"
    )
    assert registry.load(sid).params["lookback_days"] == 40
    _tamper(folder)
    with pytest.raises(ArtifactChangedError):
        registry.load(sid)
    with pytest.raises(ArtifactChangedError):
        versions.load(sid, version)
    assert versions.load(sid, 1).params["lookback_days"] == 20


def test_a_changed_candidate_cannot_swap_in_even_with_an_override(registry):
    sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
    versions = ModelVersionRegistry.on(registry)
    version, folder = _candidate(registry, versions, sid, 40)
    _tamper(folder)
    with pytest.raises(ArtifactChangedError):
        versions.swap(
            sid, version, actor="user:a", override=True, reason="the refit handles the new regime"
        )
    assert versions.live(sid).version == 1
    assert registry.load(sid).params["lookback_days"] == 20


def test_older_bundles_load_unchecked_until_their_hash_is_recorded_once(state, registry, tmp_path):
    sid = registry.register(Momentum({"lookback_days": 20}), reports=[])
    versions = ModelVersionRegistry.on(registry)
    versions.ensure_baseline(sid)
    state.execute("UPDATE strategies SET artifact_sha256 = NULL")
    state.execute("UPDATE model_versions SET artifact_sha256 = NULL")
    folder = tmp_path / "artifacts" / sid
    _tamper(folder, 30)
    assert registry.load(sid).params["lookback_days"] == 30
    assert registry.record_missing_hashes() == [sid]
    assert registry.record_missing_hashes() == []
    _tamper(folder, 31)
    with pytest.raises(ArtifactChangedError):
        registry.load(sid)
    with pytest.raises(ArtifactChangedError):
        versions.load(sid, 1)


def test_the_service_answers_a_conflict(tmp_path):
    from stonks.app.catalog import CatalogService
    from stonks.app.context import AppContext
    from stonks.app.strategies import StrategyRef, StrategyService
    from stonks.config import Settings

    settings = Settings()
    settings.state.path = tmp_path / "state.sqlite"
    settings.registry.artifacts_dir = tmp_path / "artifacts"
    with SqliteState(settings.state.path) as s:
        s.migrate()
        sid = StrategyRegistry(s, settings.registry.artifacts_dir).register(
            Momentum({"lookback_days": 20}), reports=[]
        )
    _tamper(tmp_path / "artifacts" / sid)
    ctx = AppContext(settings)
    service = StrategyService(ctx, CatalogService([]))
    with pytest.raises(ConflictError, match="changed since they were stored"):
        service.resolve(StrategyRef(strategy_id=sid))

"""Strategy ids and artifact folders are safe (REQ-STRAT-SEC-4, REQ-STRAT-SEC-9).

An id names a folder, so it is checked before any file is written. A bundle
is only loaded from the strategy's own folder under the artifacts folder,
because a fitted model inside it is unpickled.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from stonks.registry.artifact import ArtifactBundle, UntrustedArtifact
from stonks.registry.ids import UnsafeStrategyId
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
def registry(state, tmp_path) -> StrategyRegistry:
    return StrategyRegistry(state, tmp_path / "artifacts")


def _momentum() -> Momentum:
    return Momentum({"lookback_days": 20})


def _tree(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def _link(link: Path, target: Path) -> None:
    """A folder link: a junction on Windows (no admin rights), else a symlink."""
    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            check=True,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        os.symlink(target, link, target_is_directory=True)


# ---- ids (SEC-4) ----------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "../evil", "..", "a..b", "a/b", "a\\b", "/etc/x", "C:\\x", "C:x", "", " ", "a b",
        "a\n", "a\x00b", ".hidden", "_trials", "a.", "nul", "CON.txt", "é", "x" * 200,
    ],
)  # fmt: skip
def test_an_unsafe_id_is_refused_before_any_file_is_written(registry, state, tmp_path, bad):
    before = _tree(tmp_path / "artifacts")
    with pytest.raises(UnsafeStrategyId, match="letters"):
        registry.register(_momentum(), reports=[], strategy_id=bad)
    assert _tree(tmp_path / "artifacts") == before == []
    assert not (tmp_path / "evil").exists()
    assert state.sql("SELECT id FROM strategies") == []


@pytest.mark.parametrize("good", ["mom_1", "etf_trend", "Mom-1.2", "a", "0x", "console", "nul_1"])
def test_a_plain_id_is_accepted(registry, good):
    assert registry.register(_momentum(), reports=[], strategy_id=good) == good


@pytest.mark.parametrize("own", ["../../evil", "my strategy/v1", "", "...", "x" * 300, "_trials"])
def test_an_id_made_from_the_strategys_own_id_is_made_safe(registry, tmp_path, own):
    """A code strategy chooses its ``id``, so it cannot choose a folder."""
    strategy = _momentum()
    strategy.id = own
    sid = registry.register(strategy, reports=[])
    assert {p.name for p in (tmp_path / "artifacts").iterdir()} == {sid}
    assert registry.load(sid).params["lookback_days"] == 20


def test_a_report_name_cannot_leave_the_reports_folder(tmp_path):
    from stonks.core.protocols import SurvivalReport

    bundle = ArtifactBundle(
        path=tmp_path / "b",
        class_path="x:Y",
        params={},
        reports=[SurvivalReport(test_id="../../evil", passed=True, metrics={}, notes="")],
    )
    with pytest.raises(ValueError, match="letters"):
        bundle.save()
    assert not (tmp_path / "b").exists()


# ---- where a bundle is loaded from (SEC-9) ----------------------------------------


def _point_at(state, sid: str, stored: str) -> None:
    state.execute("UPDATE strategies SET artifact_path = ? WHERE id = ?", [stored, sid])


def test_a_bundle_outside_the_artifacts_folder_is_never_loaded(registry, state, tmp_path):
    sid = registry.register(_momentum(), reports=[])
    elsewhere = tmp_path / "elsewhere" / sid
    shutil.move(tmp_path / "artifacts" / sid, elsewhere)
    _point_at(state, sid, str(elsewhere))
    [handle] = registry.list_all()  # the list still works
    assert handle.artifact_path == tmp_path / "artifacts" / sid
    with pytest.raises(ArtifactChangedError):
        registry.load(sid)
    # a bundle stored before hashes were kept is missing, not changed
    state.execute("UPDATE strategies SET artifact_sha256 = NULL WHERE id = ?", [sid])
    with pytest.raises(FileNotFoundError):
        registry.load(sid)


def test_a_path_that_climbs_out_is_refused_even_when_nothing_is_there(registry, state):
    sid = registry.register(_momentum(), reports=[])
    _point_at(state, sid, "../evil")
    with pytest.raises(UntrustedArtifact, match="outside"):
        registry.load(sid)


def test_a_path_that_climbs_out_is_refused(registry, state, tmp_path):
    sid = registry.register(_momentum(), reports=[])
    shutil.copytree(tmp_path / "artifacts" / sid, tmp_path / "evil")
    _point_at(state, sid, "../evil")
    with pytest.raises(UntrustedArtifact, match="outside"):
        registry.load(sid)


def test_another_strategys_bundle_is_refused(registry, state):
    mine = registry.register(_momentum(), reports=[])
    other = registry.register(_momentum(), reports=[])
    _point_at(state, mine, other)
    with pytest.raises(UntrustedArtifact, match="outside"):
        registry.load(mine)


def test_the_whole_artifacts_folder_is_not_a_bundle(registry, state):
    sid = registry.register(_momentum(), reports=[])
    _point_at(state, sid, ".")
    with pytest.raises(UntrustedArtifact):
        registry.load(sid)


def test_a_bundle_folder_that_is_a_link_is_refused(registry, state, tmp_path):
    sid = registry.register(_momentum(), reports=[])
    shutil.move(tmp_path / "artifacts" / sid, tmp_path / "evil")
    _link(tmp_path / "artifacts" / sid, tmp_path / "evil")
    with pytest.raises(UntrustedArtifact, match="link"):
        registry.load(sid)


def test_a_link_inside_a_bundle_is_refused(registry, state, tmp_path):
    """``<id>/model`` could point at a model someone else wrote."""
    sid = registry.register(_momentum(), reports=[])
    (tmp_path / "evil").mkdir()
    _link(tmp_path / "artifacts" / sid / "model", tmp_path / "evil")
    with pytest.raises(UntrustedArtifact, match="link"):
        registry.load(sid)


def test_a_model_version_is_held_to_the_same_rule(registry, state, tmp_path):
    sid = registry.register(_momentum(), reports=[])
    versions = ModelVersionRegistry.on(registry)
    assert versions.load(sid, 1).params["lookback_days"] == 20
    shutil.copytree(tmp_path / "artifacts" / sid, tmp_path / "evil")
    state.execute(
        "UPDATE model_versions SET artifact_path = '../evil' WHERE strategy_id = ?", [sid]
    )
    with pytest.raises(UntrustedArtifact, match="outside"):
        versions.load(sid, 1)

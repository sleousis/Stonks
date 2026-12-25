"""The verify service keeps a lake snapshot of each promoted strategy and
rescores on it when asked (REQ-LAB-REPRO-9). Snapshots live under
``tmp_path``, never under ``data/``."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import stonks.app.lab_verify as service_mod
from stonks.app.errors import ConflictError, ValidationError
from stonks.app.lab_verify import LabVerifyService, VerifyRequest
from stonks.config import LabSettings, LakeConfig, RegistryConfig, Settings, StateConfig
from stonks.lab.strategy_snapshots import StrategySnapshots
from stonks.lab.verify import VerifyReport, VerifyTarget
from stonks.lab.verify_settings import LabVerifySettings
from stonks.ops import disk
from stonks.store.lake import DuckDBLake
from tests.fixtures.parallel_lab import random_walk_lake

CLASS = "stonks.strategies.examples.momentum:Momentum"


class _Ctx:
    """The parts of ``AppContext`` the service uses, over a real lake."""

    def __init__(self, settings: Settings, statuses: dict[str, str]) -> None:
        self.settings = settings
        self.statuses = statuses

    @contextmanager
    def lake(self):
        lake = DuckDBLake(self.settings.lake.path)
        try:
            yield lake
        finally:
            lake.close()

    @contextmanager
    def state(self):
        yield SimpleNamespace()

    def registry_on(self, state):
        def list_all(status=None):
            return [
                SimpleNamespace(id=sid, status=st)
                for sid, st in self.statuses.items()
                if status is None or st == status
            ]

        return SimpleNamespace(list_all=list_all)


@pytest.fixture
def ctx(tmp_path, monkeypatch) -> _Ctx:
    root = tmp_path / "data"
    random_walk_lake(root / "lake.duckdb", ["A.US", "B.US"], periods=30).close()
    settings = Settings(
        lake=LakeConfig(path=root / "lake.duckdb"),
        state=StateConfig(path=root / "state.sqlite"),
        registry=RegistryConfig(artifacts_dir=root / "artifacts"),
        lab=LabSettings(verify=LabVerifySettings(snapshot_dir=tmp_path / "kept")),
    )
    recorded: list[list[dict]] = []

    class _Checks:
        def __init__(self, state) -> None:
            pass

        def record(self, reports, **kw) -> int:
            recorded.append(list(reports))
            return len(recorded[-1])

    monkeypatch.setattr(service_mod, "VerifyCheckStore", _Checks)

    def resolve(state, registry, artifacts, key):
        if key.startswith("lab_"):
            return VerifyTarget(target=key, kind="run", class_path=CLASS, params={}, manifest={})
        return VerifyTarget(
            target=key, kind="strategy", class_path=CLASS, params={}, manifest={}, run_id="lab_1"
        )

    monkeypatch.setattr(service_mod, "resolve_target", resolve)
    context = _Ctx(settings, {"live": "active", "trial": "shadow", "old": "retired"})
    context.recorded = recorded  # type: ignore[attr-defined]
    return context


def _store(ctx: _Ctx) -> StrategySnapshots:
    cfg = ctx.settings.lab.verify
    return StrategySnapshots(cfg.snapshot_root(ctx.settings.lake.path), max_bytes=10**12)


def test_a_promoted_strategy_gets_a_snapshot_and_a_retired_one_none(ctx) -> None:
    service = LabVerifyService(ctx)  # type: ignore[arg-type]
    result = service.keep_snapshots(["live", "old", "missing"])
    assert result.taken == ["live"]
    assert _store(ctx).latest("live") is not None
    assert _store(ctx).latest("old") is None


def test_the_sweep_takes_only_missing_active_snapshots(ctx) -> None:
    service = LabVerifyService(ctx)  # type: ignore[arg-type]
    first = service.keep_snapshots()
    assert first.taken == ["live"]
    kept = _store(ctx).latest("live")
    again = service.keep_snapshots()
    assert again.taken == []
    assert _store(ctx).latest("live") == kept


def test_no_snapshot_is_taken_without_room(ctx) -> None:
    ctx.settings.lab.verify.snapshot_max_gb = 1e-9
    result = LabVerifyService(ctx).keep_snapshots(["live"])  # type: ignore[arg-type]
    assert result.taken == [] and result.full == ["live"]
    assert _store(ctx).latest("live") is None


def test_no_snapshot_is_taken_when_it_would_fill_the_disk(ctx, monkeypatch) -> None:
    """A full disk stops the lake itself, so the copy keeps the free space
    the health check asks for."""
    health = ctx.settings.production.health
    size = ctx.settings.lake.path.stat().st_size
    free = int(health.min_free_disk_gb * disk.GB) + size - 1
    monkeypatch.setattr(disk, "disk_space", lambda path: disk.DiskSpace(total=free, free=free))
    service = LabVerifyService(ctx)  # type: ignore[arg-type]
    result = service.keep_snapshots(["live"])
    assert result.taken == [] and result.full == ["live"]
    assert _store(ctx).latest("live") is None
    monkeypatch.setattr(
        disk, "disk_space", lambda path: disk.DiskSpace(total=free + size, free=free + size)
    )
    assert service.keep_snapshots(["live"]).taken == ["live"]


def test_snapshots_can_be_turned_off(ctx) -> None:
    ctx.settings.lab.verify.keep_snapshots = False
    assert LabVerifyService(ctx).keep_snapshots(["live"]).taken == []  # type: ignore[arg-type]


def test_verify_on_the_kept_snapshot_reads_it_read_only_and_keeps_no_check(
    ctx, monkeypatch
) -> None:
    service = LabVerifyService(ctx)  # type: ignore[arg-type]
    service.keep_snapshots(["live"])
    kept = _store(ctx).latest("live")
    assert kept is not None
    seen = []

    def fake_verify(target, *, lake, settings, tolerance, **_):
        seen.append((lake.read_only, lake.path))
        return VerifyReport(
            target=target.target,
            kind=target.kind,
            class_path=target.class_path,
            run_id=target.run_id,
            objective="sharpe",
            tolerance=tolerance,
            stored_score=1.0,
            current_score=1.0,
        )

    monkeypatch.setattr(service_mod, "verify", fake_verify)
    result = service.verify(VerifyRequest(targets=["live"], on_snapshot=True))
    assert seen == [(True, kept.path)]
    assert result.reports[0].snapshot == kept.name
    # a rescore on old data says nothing about today's: no stale label
    assert ctx.recorded == []  # type: ignore[attr-defined]

    # the live lake is still checked and kept as before
    service.verify(VerifyRequest(targets=["live"]))
    assert seen[-1][0] is False
    assert len(ctx.recorded) == 1  # type: ignore[attr-defined]


def test_verify_on_a_snapshot_needs_a_strategy_that_has_one(ctx, monkeypatch) -> None:
    service = LabVerifyService(ctx)  # type: ignore[arg-type]
    with pytest.raises(ConflictError, match="no kept snapshot"):
        service.verify(VerifyRequest(targets=["live"], on_snapshot=True))
    with pytest.raises(ValidationError, match="strategy"):
        service.verify(VerifyRequest(targets=["lab_9"], on_snapshot=True))
    # the sweep skips strategies without one
    result = service.verify(VerifyRequest(on_snapshot=True))
    assert result.checked == 0


def test_the_weekly_sweep_takes_missing_snapshots(ctx, monkeypatch) -> None:
    service = LabVerifyService(ctx)  # type: ignore[arg-type]
    monkeypatch.setattr(
        service_mod,
        "verify",
        lambda target, **kw: VerifyReport(
            target=target.target,
            kind=target.kind,
            class_path=CLASS,
            run_id=None,
            objective=None,
            tolerance=0.05,
        ),
    )
    service.verify(VerifyRequest(take_missing_snapshots=True))
    assert _store(ctx).latest("live") is not None


def test_a_promotion_queues_a_snapshot_job(ctx) -> None:
    submitted = []
    runner = SimpleNamespace(
        register=lambda *a, **k: None,
        submit=lambda kind, params, **kw: submitted.append((kind, params)),
    )
    service = LabVerifyService(ctx, runner)  # type: ignore[arg-type]
    service.snapshot_after_promotion("live")
    assert submitted == [(service_mod.SNAPSHOT_JOB, {"strategy_ids": ["live"]})]
    ctx.settings.lab.verify.keep_snapshots = False
    service.snapshot_after_promotion("live")
    assert len(submitted) == 1


def test_the_strategy_service_calls_its_active_hooks_after_a_promotion(monkeypatch) -> None:
    import stonks.app.strategies as strategies_mod
    from stonks.app.strategies import StrategyService

    changes = {"active": object(), "shadow": object()}
    monkeypatch.setattr(
        strategies_mod, "change_status", lambda ctx, sid, status, **kw: changes[status]
    )
    service = StrategyService(SimpleNamespace(), SimpleNamespace())  # type: ignore[arg-type]
    monkeypatch.setattr(service, "get", lambda sid, principal=None: SimpleNamespace(id=sid))
    called: list[str] = []

    def broken(sid: str) -> None:
        raise RuntimeError("no runner")

    service.on_active.extend([broken, called.append])
    assert service.set_status("s1", "active").id == "s1"
    assert called == ["s1"]
    service.set_status("s1", "shadow")
    assert called == ["s1"]
    # nothing changed (already active): no hook
    changes["active"] = None
    service.set_status("s1", "active")
    assert called == ["s1"]


def test_the_weekly_job_asks_for_the_missing_snapshots() -> None:
    from stonks.scheduling.jobs import verify_body

    body = verify_body(SimpleNamespace(params={}))  # type: ignore[arg-type]
    assert body == {"alert": True, "take_missing_snapshots": True}
    VerifyRequest.model_validate(body)

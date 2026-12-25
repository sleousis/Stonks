"""A Studio rule strategy put on trial takes the robustness reports of the
newest lab run of the same rules, when that run passed (REQ-FLOW-TEST-11).

Without them approval always needed an override: a lab run that registers is
refused once the draft is on trial."""

from __future__ import annotations

import json
from datetime import date

import pytest

import stonks.app.lab as lab_module
from stonks.app.context import AppContext
from stonks.app.lab_register import registration_reason
from stonks.app.services import Services, default_strategy_sources
from stonks.app.studio import (
    DraftCreate,
    DraftLabRunRequest,
    DraftUpdate,
    RuleStrategySource,
    StudioService,
    studio_service,
)
from stonks.core.protocols import SurvivalReport
from tests.integration.app.test_studio import TREND

WHY = "Slow investors chase a trend for weeks and pay the early ones"


class _Test:
    def __init__(self, test_id: str, passed: bool) -> None:
        self.id = test_id
        self.passed = passed

    def run(self, strategy, context) -> SurvivalReport:
        return SurvivalReport(test_id=self.id, passed=self.passed, metrics={"x": 1.0})


@pytest.fixture
def verdict(monkeypatch):
    def use(passed: bool) -> None:
        monkeypatch.setattr(
            lab_module, "build_survival_test", lambda name, options=None, **_: _Test(name, passed)
        )

    return use


@pytest.fixture
def svc(settings, seeded, fake_source):
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    services = Services.create(
        ctx, strategy_sources=[*default_strategy_sources(), RuleStrategySource()]
    )
    services.start()
    yield services
    services.shutdown()


@pytest.fixture
def studio(svc) -> StudioService:
    return studio_service(svc)


def _lab() -> DraftLabRunRequest:
    return DraftLabRunRequest(
        universe=["UP.US", "DOWN.US"],
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        budget=1,
        survival_tests=["oos"],
        hypothesis=WHY,
    )


def _tested(svc, studio, spec=TREND):
    draft = studio.create_draft(DraftCreate(name="On trial", spec={**spec, "hypothesis": WHY}))
    job = studio.submit_lab_run(draft.id, _lab())
    done = svc.jobs.wait(job.id, timeout=120)
    assert done.status == "succeeded", done.error
    return studio.get_draft(draft.id), done


def test_putting_a_tested_draft_on_trial_takes_the_runs_reports(svc, studio, verdict):
    verdict(True)
    draft, done = _tested(svc, studio)
    sid = studio.register_draft(draft.id).registered_strategy_id
    assert sid is not None
    detail = svc.strategies.get(sid)
    assert [(r.test_id, r.passed) for r in detail.survival_reports] == [("oos", True)]
    run_id = done.result["run_id"]
    history = svc.strategies.history(sid)
    assert registration_reason(run_id) in [c.reason for c in history if c.kind == "status"]
    with svc.context.registry() as registry:
        handle = next(h for h in registry.list_all() if h.id == sid)
    meta = json.loads((handle.artifact_path / "meta.json").read_text())
    assert meta["lab_run_id"] == run_id
    assert meta["hypothesis"] == WHY


def test_a_failed_run_gives_no_reports(svc, studio, verdict):
    verdict(False)
    draft, _ = _tested(svc, studio)
    sid = studio.register_draft(draft.id).registered_strategy_id
    assert svc.strategies.get(sid).survival_reports == []


def test_reports_of_a_tuned_value_need_that_value_in_the_draft(svc, studio, verdict):
    """The run judged the best value it found, not the one in the draft."""
    verdict(True)
    path = "indicators[0].period"
    spec = {**TREND, "tunables": [{"path": path, "low": 3, "high": 8}]}
    draft, done = _tested(svc, studio, spec)
    best = done.result["best_params"]["spec"]
    other = 3 if best["indicators"][0]["period"] != 3 else 4
    rules = json.loads(json.dumps(best))
    rules["indicators"][0]["period"] = other
    assert studio._passed_lab_run(draft.id, rules) is None
    reports, _, run_id = studio._passed_lab_run(draft.id, best)
    assert [r.test_id for r in reports] == ["oos"]
    assert run_id == done.result["run_id"]


def test_reports_of_other_rules_are_not_taken(svc, studio, verdict):
    verdict(True)
    draft, _ = _tested(svc, studio)
    changed = {**draft.spec, "rank": {"by": "slow"}}
    studio.update_draft(draft.id, DraftUpdate(spec=changed, base_revision=draft.revision))
    sid = studio.register_draft(draft.id).registered_strategy_id
    assert svc.strategies.get(sid).survival_reports == []
    # a new name or hypothesis is still the same rules
    verdict(True)
    other, _ = _tested(svc, studio)
    renamed = {**other.spec, "name": "renamed"}
    studio.update_draft(other.id, DraftUpdate(spec=renamed, base_revision=other.revision))
    kept = studio.register_draft(other.id).registered_strategy_id
    assert [r.test_id for r in svc.strategies.get(kept).survival_reports] == ["oos"]
